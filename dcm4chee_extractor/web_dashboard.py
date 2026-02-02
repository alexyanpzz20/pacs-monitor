#!/usr/bin/env python3
"""
Web Dashboard - Interfaz de Administración

Dashboard web con:
- Estadísticas en tiempo real
- Tabla de estudios (enviados, pendientes, fallidos)
- Logs de actividad
- Acciones manuales (reenviar, ignorar, forzar extracción)
"""

import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from threading import Thread
import configparser

from flask import Flask, render_template, jsonify, request, send_from_directory
from flask_cors import CORS
from datetime import datetime, timedelta

logger = logging.getLogger('DCM4CHEExtractor')


def create_app(engine, config: configparser.ConfigParser, app_dir: Path):
    """Crea la aplicación Flask."""
    
    app = Flask(__name__,
                template_folder=str(app_dir / 'templates'),
                static_folder=str(app_dir / 'static'))
    CORS(app)
    
    # Referencias al motor y tracker
    app.engine = engine
    app.tracker = engine.tracker
    app.connector = engine.connector
    
    # ===========================================
    # RUTAS DE LA API
    # ===========================================
    
    @app.route('/')
    def index():
        """Página principal del dashboard."""
        return render_template('dashboard.html')
    
    @app.route('/api/status')
    def api_status():
        """Estado general del sistema."""
        status = app.engine.get_status()
        return jsonify(status)
    
    @app.route('/api/stats')
    def api_stats():
        """Estadísticas del tracker."""
        stats = app.tracker.get_statistics()
        
        # Agregar estadísticas de DCM4CHEE
        dcm4chee_stats = app.connector.get_statistics()
        stats['dcm4chee'] = dcm4chee_stats
        
        return jsonify(stats)
    
    @app.route('/api/studies')
    def api_studies():
        """Lista de estudios con filtros."""
        limit = request.args.get('limit', 100, type=int)
        status_filter = request.args.get('status', None)
        period = request.args.get('period', None)
        
        since_date = None
        if period == 'today':
            since_date = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        elif period == 'week':
            since_date = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=7)
        
        studies = app.tracker.get_all_studies(limit, status_filter, since_date)
        return jsonify(studies)
    
    @app.route('/api/studies/pending')
    def api_pending():
        """Estudios pendientes de envío."""
        studies = app.tracker.get_pending_studies()
        return jsonify(studies)
    
    @app.route('/api/studies/failed')
    def api_failed():
        """Estudios fallidos."""
        max_retries = config.getint('RETRY', 'max_retries', fallback=3)
        studies = app.tracker.get_failed_studies(max_retries + 10)  # Incluir los que ya excedieron
        return jsonify(studies)
    
    @app.route('/api/studies/in-progress')
    def api_in_progress():
        """Estudios actualmente recibiendo imágenes en DCM4CHEE."""
        studies = app.connector.get_studies_in_progress()
        return jsonify(studies)
    
    @app.route('/api/logs/activity')
    def api_activity_logs():
        """Logs de actividad."""
        limit = request.args.get('limit', 100, type=int)
        level = request.args.get('level', None)
        logs = app.tracker.get_activity_logs(limit, level)
        return jsonify(logs)
    
    @app.route('/api/logs/extraction')
    def api_extraction_logs():
        """Logs de ciclos de extracción."""
        limit = request.args.get('limit', 50, type=int)
        logs = app.tracker.get_extraction_logs(limit)
        return jsonify(logs)
    
    @app.route('/api/extract', methods=['POST'])
    def api_force_extract():
        """Fuerza una extracción manual."""
        dry_run = request.json.get('dry_run', False) if request.json else False
        
        # Ejecutar en un hilo para no bloquear
        def run_extraction():
            result = app.engine.extract_once(dry_run=dry_run)
            app.tracker.log_activity(
                f"Extracción manual: {result.get('sent', 0)} enviados, "
                f"{result.get('failed', 0)} fallidos",
                level='INFO'
            )
        
        thread = Thread(target=run_extraction)
        thread.start()
        
        return jsonify({'status': 'started', 'dry_run': dry_run})
    
    @app.route('/api/studies/<study_uid>/retry', methods=['POST'])
    def api_retry_study(study_uid):
        """Reintenta enviar un estudio específico."""
        # Resetear el estudio para reintento
        app.tracker.reset_failed_study(study_uid)
        
        # Obtener info del estudio
        study_info = app.connector.get_study_by_uid(study_uid)
        
        if not study_info:
            return jsonify({'error': 'Estudio no encontrado en DCM4CHEE'}), 404
        
        # Obtener archivos
        files = app.connector.get_study_files(study_info['study_pk'])
        
        if not files:
            return jsonify({'error': 'Archivos no encontrados'}), 404
        
        # Enviar
        success, sent, failed, error = app.engine.sender.send_study_batch(files, study_info)
        
        if success:
            app.tracker.mark_study_sent(study_uid, sent)
            app.tracker.log_activity(
                f"Reenvío manual exitoso: {study_info['patient_name']}",
                level='INFO',
                study_uid=study_uid
            )
            return jsonify({'status': 'success', 'sent': sent})
        else:
            app.tracker.mark_study_failed(study_uid, error)
            return jsonify({'status': 'failed', 'error': error}), 500
    
    @app.route('/api/studies/<study_uid>/ignore', methods=['POST'])
    def api_ignore_study(study_uid):
        """Marca un estudio como ignorado."""
        ignored = request.json.get('ignored', True) if request.json else True
        app.tracker.mark_study_ignored(study_uid, ignored)
        
        action = "ignorado" if ignored else "des-ignorado"
        app.tracker.log_activity(
            f"Estudio {action} manualmente",
            level='INFO',
            study_uid=study_uid
        )
        
        return jsonify({'status': 'ok', 'ignored': ignored})
    
    @app.route('/api/test-connections', methods=['POST'])
    def api_test_connections():
        """Prueba las conexiones."""
        results = {
            'dcm4chee': False,
            'destinations': {},
            'dcm4chee_message': ''
        }
        
        # Probar DCM4CHEE
        try:
            if app.connector.connect():
                results['dcm4chee'] = True
                results['dcm4chee_message'] = 'Conexión exitosa'
                app.connector.disconnect()
            else:
                results['dcm4chee_message'] = 'No se pudo conectar'
        except Exception as e:
            results['dcm4chee_message'] = str(e)
        
        # Probar todos los destinos
        dest_results = app.engine.sender.test_all_connections()
        results['destinations'] = dest_results
        
        return jsonify(results)
    
    @app.route('/api/history/clear', methods=['POST'])
    def api_clear_history():
        """Limpia el historial de estudios (tracking.db)."""
        try:
            # Eliminar todos los registros de la tabla studies
            with app.tracker.db_lock:
                conn = sqlite3.connect(str(app.tracker.db_path))
                cursor = conn.cursor()
                cursor.execute("DELETE FROM studies")
                cursor.execute("DELETE FROM extraction_logs")
                cursor.execute("DELETE FROM activity_logs")
                # Reiniciar autoincrement
                cursor.execute("DELETE FROM sqlite_sequence WHERE name='studies'")
                conn.commit()
                conn.close()
            
            logger.info("[ADMIN] Historial limpiado manualmente")
            return jsonify({'status': 'ok', 'message': 'Historial eliminado'})
        except Exception as e:
            logger.error(f"Error limpiando historial: {e}")
            return jsonify({'error': str(e)}), 500

    @app.route('/api/config')
    def api_config():
        """Obtiene la configuración actual (sin contraseñas)."""
        cfg = {
            'dcm4chee': {
                'host': config.get('DCM4CHEE', 'host'),
                'port': config.getint('DCM4CHEE', 'port'),
                'database': config.get('DCM4CHEE', 'database')
            },
            'destination': {
                'ae_title': config.get('DESTINATION', 'ae_title'),
                'host': config.get('DESTINATION', 'host'),
                'port': config.getint('DESTINATION', 'port')
            },
            'extraction': {
                'check_interval': config.getint('EXTRACTION', 'check_interval_minutes'),
                'completion_threshold': config.getint('EXTRACTION', 'completion_threshold_minutes'),
                'start_from_date': config.get('EXTRACTION', 'start_from_date')
            },
            'retry': {
                'enabled': config.getboolean('RETRY', 'enabled'),
                'max_retries': config.getint('RETRY', 'max_retries'),
                'retry_delay': config.getint('RETRY', 'retry_delay_minutes')
            }
        }
        return jsonify(cfg)
    
    return app


def run_dashboard(engine, config: configparser.ConfigParser, app_dir: Path):
    """Inicia el servidor del dashboard."""
    host = config.get('DASHBOARD', 'host', fallback='0.0.0.0')
    port = config.getint('DASHBOARD', 'port', fallback=5081)
    
    app = create_app(engine, config, app_dir)
    
    logger.info(f"[WEB] Dashboard disponible en http://{host}:{port}")
    
    # Usar un servidor de producción simple (no debug)
    from werkzeug.serving import make_server
    server = make_server(host, port, app, threaded=True)
    server.serve_forever()


def start_dashboard_thread(engine, config: configparser.ConfigParser, app_dir: Path) -> Thread:
    """Inicia el dashboard en un hilo separado."""
    thread = Thread(
        target=run_dashboard,
        args=(engine, config, app_dir),
        daemon=True
    )
    thread.start()
    return thread
