"""
PACS Infrastructure Monitor - Alert System
Handles email and WhatsApp notifications for critical events
"""
import os
import asyncio
import logging
from datetime import datetime
from typing import Optional, Dict, List
import aiosmtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import httpx

logger = logging.getLogger(__name__)


class AlertConfig:
    """Alert system configuration from environment variables"""
    # Email settings
    SMTP_HOST: str = os.getenv('SMTP_HOST', 'smtp.gmail.com')
    SMTP_PORT: int = int(os.getenv('SMTP_PORT', '587'))
    SMTP_USER: str = os.getenv('SMTP_USER', '')
    SMTP_PASS: str = os.getenv('SMTP_PASS', '')
    SMTP_FROM: str = os.getenv('SMTP_FROM', '')
    ALERT_RECIPIENTS: List[str] = os.getenv('ALERT_RECIPIENTS', '').split(',')
    
    # WhatsApp (Wati.io) settings
    WATI_API_URL: str = os.getenv('WATI_API_URL', 'https://live-server-101234.wati.io')
    WATI_API_KEY: str = os.getenv('WATI_API_KEY', '')
    WATI_PHONE: str = os.getenv('WATI_PHONE', '')  # Phone to receive alerts
    
    @classmethod
    def email_configured(cls) -> bool:
        return bool(cls.SMTP_USER and cls.SMTP_PASS and cls.ALERT_RECIPIENTS[0])
    
    @classmethod
    def whatsapp_configured(cls) -> bool:
        return bool(cls.WATI_API_KEY and cls.WATI_PHONE)


async def send_email_alert(
    subject: str,
    body: str,
    severity: str = 'warning'
) -> bool:
    """Send email alert to configured recipients"""
    if not AlertConfig.email_configured():
        logger.warning("Email not configured, skipping alert")
        return False
    
    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = f"[PACS Monitor] [{severity.upper()}] {subject}"
        msg['From'] = AlertConfig.SMTP_FROM or AlertConfig.SMTP_USER
        msg['To'] = ', '.join(AlertConfig.ALERT_RECIPIENTS)
        
        # HTML email body with styling
        html_body = f"""
        <html>
        <body style="font-family: Arial, sans-serif; padding: 20px;">
            <div style="background-color: {'#ff4444' if severity == 'critical' else '#ffaa00'}; 
                        color: white; padding: 15px; border-radius: 5px; margin-bottom: 20px;">
                <h2 style="margin: 0;">⚠️ {severity.upper()} Alert</h2>
            </div>
            <div style="padding: 20px; background-color: #f5f5f5; border-radius: 5px;">
                {body.replace(chr(10), '<br>')}
            </div>
            <p style="color: #666; font-size: 12px; margin-top: 20px;">
                Sent by PACS Infrastructure Monitor at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
            </p>
        </body>
        </html>
        """
        
        msg.attach(MIMEText(body, 'plain'))
        msg.attach(MIMEText(html_body, 'html'))
        
        await aiosmtplib.send(
            msg,
            hostname=AlertConfig.SMTP_HOST,
            port=AlertConfig.SMTP_PORT,
            username=AlertConfig.SMTP_USER,
            password=AlertConfig.SMTP_PASS,
            start_tls=True
        )
        
        logger.info(f"Email alert sent: {subject}")
        return True
        
    except Exception as e:
        logger.error(f"Failed to send email: {e}")
        return False


async def send_whatsapp_alert(
    message: str,
    severity: str = 'critical'
) -> bool:
    """Send WhatsApp alert via Wati.io API"""
    if not AlertConfig.whatsapp_configured():
        logger.warning("WhatsApp not configured, skipping alert")
        return False
    
    try:
        # Only send critical alerts via WhatsApp
        if severity != 'critical':
            return False
        
        async with httpx.AsyncClient() as client:
            # Using Wati.io sendSessionMessage API
            response = await client.post(
                f"{AlertConfig.WATI_API_URL}/api/v1/sendSessionMessage/{AlertConfig.WATI_PHONE}",
                headers={
                    "Authorization": f"Bearer {AlertConfig.WATI_API_KEY}",
                    "Content-Type": "application/json"
                },
                json={
                    "messageText": f"🚨 *PACS Monitor Alert*\n\n{message}"
                },
                timeout=30.0
            )
            
            if response.status_code == 200:
                logger.info(f"WhatsApp alert sent to {AlertConfig.WATI_PHONE}")
                return True
            else:
                logger.error(f"WhatsApp API error: {response.status_code} - {response.text}")
                return False
                
    except Exception as e:
        logger.error(f"Failed to send WhatsApp: {e}")
        return False


def format_alert_message(alert: Dict) -> str:
    """Format alert data into readable message"""
    lines = [
        f"Institution: {alert.get('institution_name', 'Unknown')}",
        f"Host: {alert.get('hostname', 'Unknown')} ({alert.get('host_type', 'Unknown')})",
        f"Alert: {alert.get('message', 'No message')}",
        f"Type: {alert.get('alert_type', 'Unknown')}",
        f"Time: {alert.get('created_at', 'Unknown')}"
    ]
    
    if alert.get('details'):
        lines.append(f"Details: {alert.get('details')}")
    
    return '\n'.join(lines)


async def process_pending_alerts():
    """Process and send pending alert notifications"""
    from database import get_pending_notifications, mark_alert_notified
    
    # Process email notifications
    email_alerts = get_pending_notifications('email')
    for alert in email_alerts:
        message = format_alert_message(alert)
        subject = f"{alert.get('hostname', 'Unknown')}: {alert.get('message', 'Alert')}"
        
        if await send_email_alert(subject, message, alert.get('severity', 'warning')):
            mark_alert_notified(alert['id'], 'email')
    
    # Process WhatsApp notifications (critical only)
    whatsapp_alerts = get_pending_notifications('whatsapp')
    for alert in whatsapp_alerts:
        message = format_alert_message(alert)
        
        if await send_whatsapp_alert(message, alert.get('severity', 'warning')):
            mark_alert_notified(alert['id'], 'whatsapp')


# Alert conditions checker
def check_disk_smart_alerts(host_id: int, smart_data: Dict) -> Optional[Dict]:
    """Check SMART data for disk health issues"""
    critical_attrs = [
        'Reallocated_Sector_Ct',
        'Current_Pending_Sector', 
        'Offline_Uncorrectable'
    ]
    
    issues = []
    for disk, attrs in smart_data.items():
        for attr in critical_attrs:
            if attr in attrs and int(attrs.get(attr, 0)) > 0:
                issues.append(f"{disk}: {attr}={attrs[attr]}")
    
    if issues:
        return {
            'alert_type': 'disk_smart',
            'severity': 'critical',
            'message': 'SMART errors detected',
            'details': {'issues': issues}
        }
    return None


def check_raid_alerts(host_id: int, raid_data: Dict) -> Optional[Dict]:
    """Check RAID status for degradation"""
    status = raid_data.get('status', '').lower()
    
    if status in ['degraded', 'rebuilding', 'crashed']:
        return {
            'alert_type': 'raid_status',
            'severity': 'critical',
            'message': f'RAID status: {status.upper()}',
            'details': raid_data
        }
    return None


def check_disk_space_alerts(host_id: int, disk_data: Dict) -> Optional[Dict]:
    """Check for low disk space"""
    warning_threshold = 10  # percent free
    
    low_disks = []
    for mount, info in disk_data.items():
        percent_free = info.get('percent_free', 100)
        if percent_free < warning_threshold:
            low_disks.append(f"{mount}: {percent_free}% free")
    
    if low_disks:
        return {
            'alert_type': 'disk_space',
            'severity': 'warning' if all(float(d.split('%')[0].split(': ')[1]) > 5 for d in low_disks) else 'critical',
            'message': 'Low disk space',
            'details': {'disks': low_disks}
        }
    return None


def check_service_alerts(host_id: int, services_data: Dict) -> Optional[Dict]:
    """Check for stopped critical services"""
    critical_services = ['dcm4chee', 'jboss', 'mysql', 'postgresql']
    
    stopped = []
    for service, status in services_data.items():
        service_lower = service.lower()
        if any(cs in service_lower for cs in critical_services):
            if status.lower() not in ['running', 'active']:
                stopped.append(service)
    
    if stopped:
        return {
            'alert_type': 'service_stopped',
            'severity': 'critical',
            'message': f'Critical service(s) stopped: {", ".join(stopped)}',
            'details': {'services': stopped}
        }
    return None
