/**
 * PACS Monitor Dashboard - JavaScript Application
 */

// API Configuration
const API_BASE = '';

// State
let authToken = localStorage.getItem('auth_token');
let currentView = 'overview';
let refreshInterval = null;

// DOM Elements
const loginScreen = document.getElementById('login-screen');
const dashboard = document.getElementById('dashboard');
const loginForm = document.getElementById('login-form');
const loginError = document.getElementById('login-error');

// Initialize
document.addEventListener('DOMContentLoaded', () => {
    if (authToken) {
        showDashboard();
    }
    setupEventListeners();
});

// Event Listeners Setup
function setupEventListeners() {
    // Login
    loginForm.addEventListener('submit', handleLogin);

    // Logout
    document.getElementById('logout-btn').addEventListener('click', handleLogout);

    // Navigation
    document.querySelectorAll('.nav-item').forEach(item => {
        item.addEventListener('click', (e) => {
            e.preventDefault();
            const view = item.dataset.view;
            if (view) navigateTo(view);
        });
    });

    // Refresh button
    document.getElementById('refresh-btn').addEventListener('click', refreshData);

    // Add institution
    document.getElementById('add-institution-btn').addEventListener('click', () => {
        document.getElementById('modal-add-institution').classList.remove('hidden');
    });

    // Add institution form
    document.getElementById('add-institution-form').addEventListener('submit', handleAddInstitution);

    // Modal close buttons
    document.querySelectorAll('.modal-close').forEach(btn => {
        btn.addEventListener('click', () => {
            btn.closest('.modal').classList.add('hidden');
            // Reset form if exists
            const form = btn.closest('.modal').querySelector('form');
            if (form) form.reset();
            document.getElementById('api-key-result')?.classList.add('hidden');
        });
    });

    // Back button in hosts view
    document.getElementById('back-to-institutions').addEventListener('click', () => {
        navigateTo('overview');
    });

    // Close modals on backdrop click
    document.querySelectorAll('.modal').forEach(modal => {
        modal.addEventListener('click', (e) => {
            if (e.target === modal) {
                modal.classList.add('hidden');
            }
        });
    });
}

// Authentication
async function handleLogin(e) {
    e.preventDefault();
    const password = document.getElementById('password').value;

    try {
        const response = await fetch(`${API_BASE}/api/auth/login`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ password })
        });

        if (!response.ok) {
            throw new Error('Contraseña incorrecta');
        }

        const data = await response.json();
        authToken = data.access_token;
        localStorage.setItem('auth_token', authToken);

        loginError.classList.add('hidden');
        showDashboard();

    } catch (error) {
        loginError.textContent = error.message;
        loginError.classList.remove('hidden');
    }
}

function handleLogout() {
    authToken = null;
    localStorage.removeItem('auth_token');
    showLogin();
}

function showLogin() {
    loginScreen.classList.remove('hidden');
    dashboard.classList.add('hidden');
    if (refreshInterval) clearInterval(refreshInterval);
}

function showDashboard() {
    loginScreen.classList.add('hidden');
    dashboard.classList.remove('hidden');
    navigateTo('overview');
    startAutoRefresh();
}

// Navigation
function navigateTo(view) {
    currentView = view;

    // Update nav items
    document.querySelectorAll('.nav-item').forEach(item => {
        item.classList.toggle('active', item.dataset.view === view);
    });

    // Update views
    document.querySelectorAll('.view').forEach(v => {
        v.classList.remove('active');
    });
    document.getElementById(`view-${view}`)?.classList.add('active');

    // Update title
    const titles = {
        'overview': 'Vista General',
        'institutions': 'Instituciones',
        'hosts': 'Hosts',
        'alerts': 'Alertas',
        'settings': 'Configuración'
    };
    document.getElementById('page-title').textContent = titles[view] || view;

    // Load data for view
    loadViewData(view);
}

async function loadViewData(view) {
    switch (view) {
        case 'overview':
            await Promise.all([loadSummary(), loadInstitutions()]);
            break;
        case 'institutions':
            await loadInstitutionsList();
            break;
        case 'alerts':
            await loadAlerts();
            break;
    }
}

// API Calls
async function apiCall(endpoint, options = {}) {
    const response = await fetch(`${API_BASE}${endpoint}`, {
        ...options,
        headers: {
            'Authorization': `Bearer ${authToken}`,
            'Content-Type': 'application/json',
            ...options.headers
        }
    });

    if (response.status === 401) {
        handleLogout();
        throw new Error('Session expired');
    }

    if (!response.ok) {
        throw new Error(`API Error: ${response.status}`);
    }

    return response.json();
}

// Data Loading
async function loadSummary() {
    try {
        const data = await apiCall('/api/dashboard/summary');

        document.getElementById('total-institutions').textContent = data.total_institutions;
        document.getElementById('hosts-online').textContent = data.hosts.online;
        document.getElementById('hosts-offline').textContent = data.hosts.offline;

        const totalAlerts = (data.alerts.critical || 0) + (data.alerts.warning || 0);
        document.getElementById('active-alerts').textContent = totalAlerts;

        // Update alert badge in sidebar
        const alertBadge = document.getElementById('alert-badge');
        if (totalAlerts > 0) {
            alertBadge.textContent = totalAlerts;
            alertBadge.classList.remove('hidden');
        } else {
            alertBadge.classList.add('hidden');
        }

        updateLastUpdate();
    } catch (error) {
        console.error('Error loading summary:', error);
    }
}

async function loadInstitutions() {
    try {
        const institutions = await apiCall('/api/institutions');
        const grid = document.getElementById('institutions-grid');

        if (institutions.length === 0) {
            grid.innerHTML = `
                <div class="empty-state" style="grid-column: 1 / -1;">
                    <svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 22V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v18Z"/><path d="M6 12H4a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2h2"/><path d="M18 9h2a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-2"/></svg>
                    <h4>Sin instituciones</h4>
                    <p>Agrega tu primera institución desde el menú "Instituciones"</p>
                </div>
            `;
            return;
        }

        grid.innerHTML = institutions.map(inst => {
            const status = inst.hosts_offline > 0 ?
                (inst.hosts_offline >= inst.host_count ? 'critical' : 'warning') : 'healthy';
            const statusText = status === 'healthy' ? 'Saludable' :
                (status === 'warning' ? 'Advertencia' : 'Crítico');

            return `
                <div class="institution-card" data-id="${inst.id}">
                    <div class="institution-card-header">
                        <h4>${escapeHtml(inst.name)}</h4>
                        <span class="institution-status ${status}">
                            <span class="stat-dot ${status === 'healthy' ? 'online' : 'offline'}"></span>
                            ${statusText}
                        </span>
                    </div>
                    <p class="institution-location">${escapeHtml(inst.location || 'Sin ubicación')}</p>
                    <div class="institution-stats">
                        <div class="stat-item">
                            <span class="stat-dot online"></span>
                            <span class="stat-value">${inst.hosts_online}</span>
                            <span class="stat-label">Online</span>
                        </div>
                        <div class="stat-item">
                            <span class="stat-dot offline"></span>
                            <span class="stat-value">${inst.hosts_offline}</span>
                            <span class="stat-label">Offline</span>
                        </div>
                    </div>
                </div>
            `;
        }).join('');

        // Add click handlers
        grid.querySelectorAll('.institution-card').forEach(card => {
            card.addEventListener('click', () => {
                const id = card.dataset.id;
                const inst = institutions.find(i => i.id == id);
                loadHosts(id, inst.name);
            });
        });

    } catch (error) {
        console.error('Error loading institutions:', error);
    }
}

async function loadInstitutionsList() {
    try {
        const institutions = await apiCall('/api/institutions');
        const list = document.getElementById('institutions-list');

        if (institutions.length === 0) {
            list.innerHTML = `
                <div class="empty-state">
                    <h4>Sin instituciones</h4>
                    <p>Haz clic en "Nueva Institución" para agregar una</p>
                </div>
            `;
            return;
        }

        list.innerHTML = institutions.map(inst => `
            <div class="institution-row">
                <div class="institution-row-info">
                    <h4>${escapeHtml(inst.name)}</h4>
                    <p>${escapeHtml(inst.location || 'Sin ubicación')} • ${inst.host_count} hosts</p>
                </div>
                <div class="flex gap-1">
                    <span class="stat-item">
                        <span class="stat-dot online"></span>
                        <span>${inst.hosts_online} online</span>
                    </span>
                </div>
            </div>
        `).join('');

    } catch (error) {
        console.error('Error loading institutions list:', error);
    }
}

async function loadHosts(institutionId, institutionName) {
    try {
        document.getElementById('institution-name').textContent = institutionName;

        // Show hosts view
        document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
        document.getElementById('view-hosts').classList.add('active');
        document.getElementById('page-title').textContent = institutionName;

        const hosts = await apiCall(`/api/institutions/${institutionId}/hosts`);
        const grid = document.getElementById('hosts-grid');

        if (hosts.length === 0) {
            grid.innerHTML = `
                <div class="empty-state" style="grid-column: 1 / -1;">
                    <h4>Sin hosts reportando</h4>
                    <p>Instala el agente en los equipos de esta institución</p>
                </div>
            `;
            return;
        }

        grid.innerHTML = hosts.map(host => {
            const typeIcon = getHostTypeIcon(host.host_type);
            const metrics = host.metrics || {};
            const system = metrics.system?.data || {};

            const cpuPercent = system.cpu_percent || 0;
            const ramPercent = system.ram_percent || 0;

            return `
                <div class="host-card" data-id="${host.id}">
                    <div class="host-card-header">
                        <div class="host-type-icon ${host.host_type}">
                            ${typeIcon}
                        </div>
                        <div class="host-info">
                            <h4>${escapeHtml(host.hostname)}</h4>
                            <p>${host.host_type} • ${host.ip_address || 'IP desconocida'}</p>
                        </div>
                        <div class="host-status-badge ${host.status}"></div>
                    </div>
                    <div class="host-metrics">
                        <div class="metric-item">
                            <div class="metric-label">CPU</div>
                            <div class="metric-value">${cpuPercent.toFixed(1)}%</div>
                            <div class="metric-bar">
                                <div class="metric-bar-fill ${getBarClass(cpuPercent)}" style="width: ${cpuPercent}%"></div>
                            </div>
                        </div>
                        <div class="metric-item">
                            <div class="metric-label">RAM</div>
                            <div class="metric-value">${ramPercent.toFixed(1)}%</div>
                            <div class="metric-bar">
                                <div class="metric-bar-fill ${getBarClass(ramPercent)}" style="width: ${ramPercent}%"></div>
                            </div>
                        </div>
                    </div>
                </div>
            `;
        }).join('');

        // Add click handlers for host details
        grid.querySelectorAll('.host-card').forEach(card => {
            card.addEventListener('click', () => {
                const host = hosts.find(h => h.id == card.dataset.id);
                showHostDetail(host);
            });
        });

    } catch (error) {
        console.error('Error loading hosts:', error);
    }
}

async function loadAlerts() {
    try {
        const alerts = await apiCall('/api/alerts');
        const list = document.getElementById('alerts-list');

        if (alerts.length === 0) {
            list.innerHTML = `
                <div class="empty-state">
                    <svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>
                    <h4>Sin alertas activas</h4>
                    <p>Todos los sistemas funcionan correctamente</p>
                </div>
            `;
            return;
        }

        list.innerHTML = alerts.map(alert => `
            <div class="alert-item ${alert.severity}">
                <div class="alert-icon ${alert.severity}">
                    <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4"/><path d="M12 17h.01"/></svg>
                </div>
                <div class="alert-content">
                    <div class="alert-header">
                        <h4>${escapeHtml(alert.institution_name)} - ${escapeHtml(alert.hostname)}</h4>
                        <span class="alert-badge ${alert.severity}">${alert.severity}</span>
                    </div>
                    <p class="alert-message">${escapeHtml(alert.message)}</p>
                    <p class="alert-meta">Tipo: ${alert.alert_type} • ${formatDate(alert.created_at)}</p>
                </div>
                <div class="alert-actions">
                    <button class="btn-resolve" data-id="${alert.id}">Resolver</button>
                </div>
            </div>
        `).join('');

        // Add resolve handlers
        list.querySelectorAll('.btn-resolve').forEach(btn => {
            btn.addEventListener('click', async (e) => {
                e.stopPropagation();
                await resolveAlert(btn.dataset.id);
            });
        });

    } catch (error) {
        console.error('Error loading alerts:', error);
    }
}

async function resolveAlert(alertId) {
    try {
        await apiCall(`/api/alerts/${alertId}/resolve`, { method: 'POST' });
        await loadAlerts();
        await loadSummary();
    } catch (error) {
        console.error('Error resolving alert:', error);
    }
}

async function handleAddInstitution(e) {
    e.preventDefault();

    const name = document.getElementById('inst-name').value;
    const location = document.getElementById('inst-location').value;

    try {
        const result = await apiCall('/api/institutions', {
            method: 'POST',
            body: JSON.stringify({ name, location })
        });

        // Show API key
        document.getElementById('add-institution-form').classList.add('hidden');
        document.getElementById('new-api-key').textContent = result.api_key;
        document.getElementById('api-key-result').classList.remove('hidden');

        // Refresh data
        await loadInstitutions();
        await loadInstitutionsList();
        await loadSummary();

    } catch (error) {
        alert('Error al crear institución: ' + error.message);
    }
}

function showHostDetail(host) {
    const modal = document.getElementById('modal-host-detail');
    document.getElementById('modal-host-name').textContent = host.hostname;

    const content = document.getElementById('host-detail-content');
    const metrics = host.metrics || {};
    const system = metrics.system?.data || {};
    const disks = metrics.disks?.data || {};
    const smart = metrics.smart?.data || {};
    const services = metrics.services?.data || {};

    content.innerHTML = `
        <div class="detail-section">
            <h4>💻 Sistema</h4>
            <div class="detail-grid">
                <div class="detail-item">
                    <div class="detail-label">Tipo</div>
                    <div class="detail-value">${host.host_type}</div>
                </div>
                <div class="detail-item">
                    <div class="detail-label">Estado</div>
                    <div class="detail-value">${host.status}</div>
                </div>
                <div class="detail-item">
                    <div class="detail-label">IP</div>
                    <div class="detail-value">${host.ip_address || 'N/A'}</div>
                </div>
                <div class="detail-item">
                    <div class="detail-label">Última vez visto</div>
                    <div class="detail-value">${formatDate(host.last_seen)}</div>
                </div>
                <div class="detail-item">
                    <div class="detail-label">CPU</div>
                    <div class="detail-value">${(system.cpu_percent || 0).toFixed(1)}%</div>
                </div>
                <div class="detail-item">
                    <div class="detail-label">RAM</div>
                    <div class="detail-value">${(system.ram_percent || 0).toFixed(1)}%</div>
                </div>
            </div>
        </div>
        
        <div class="detail-section">
            <h4>💾 Discos</h4>
            <div class="disk-list">
                ${Object.entries(disks).map(([mount, info]) => `
                    <div class="disk-item">
                        <div class="disk-header">
                            <span class="disk-name">${escapeHtml(mount)}</span>
                            <span class="disk-usage">${formatBytes(info.used || 0)} / ${formatBytes(info.total || 0)}</span>
                        </div>
                        <div class="metric-bar">
                            <div class="metric-bar-fill ${getBarClass(info.percent || 0)}" style="width: ${info.percent || 0}%"></div>
                        </div>
                    </div>
                `).join('') || '<p style="color: var(--text-muted)">Sin datos de disco</p>'}
            </div>
        </div>
        
        ${Object.keys(smart).length > 0 ? `
        <div class="detail-section">
            <h4>🔍 SMART</h4>
            <div class="disk-list">
                ${Object.entries(smart).map(([disk, attrs]) => `
                    <div class="disk-item">
                        <div class="disk-name" style="margin-bottom: 8px">${escapeHtml(disk)}</div>
                        <div class="detail-grid">
                            ${Object.entries(attrs).map(([attr, value]) => `
                                <div class="detail-item">
                                    <div class="detail-label">${attr}</div>
                                    <div class="detail-value" style="color: ${getSmartColor(attr, value)}">${value}</div>
                                </div>
                            `).join('')}
                        </div>
                    </div>
                `).join('')}
            </div>
        </div>
        ` : ''}
        
        ${Object.keys(services).length > 0 ? `
        <div class="detail-section">
            <h4>⚙️ Servicios</h4>
            <div class="detail-grid">
                ${Object.entries(services).map(([service, status]) => `
                    <div class="detail-item">
                        <div class="detail-label">${escapeHtml(service)}</div>
                        <div class="detail-value" style="color: ${status.toLowerCase() === 'running' ? 'var(--success)' : 'var(--danger)'}">${status}</div>
                    </div>
                `).join('')}
            </div>
        </div>
        ` : ''}
    `;

    modal.classList.remove('hidden');
}

// Utilities
function escapeHtml(str) {
    if (!str) return '';
    return str.replace(/[&<>"']/g, char => ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#039;'
    })[char]);
}

function formatDate(dateStr) {
    if (!dateStr) return 'N/A';
    const date = new Date(dateStr);
    return date.toLocaleString('es-EC', {
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit'
    });
}

function formatBytes(bytes) {
    if (bytes === 0) return '0 B';
    const k = 1024;
    const sizes = ['B', 'KB', 'MB', 'GB', 'TB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i];
}

function getBarClass(percent) {
    if (percent < 60) return 'low';
    if (percent < 85) return 'medium';
    return 'high';
}

function getSmartColor(attr, value) {
    const criticalAttrs = ['Reallocated_Sector_Ct', 'Current_Pending_Sector', 'Offline_Uncorrectable'];
    if (criticalAttrs.includes(attr) && parseInt(value) > 0) {
        return 'var(--danger)';
    }
    return 'var(--text-primary)';
}

function getHostTypeIcon(type) {
    const icons = {
        linux: '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect width="18" height="18" x="3" y="3" rx="2"/><path d="M7 7h10"/><path d="M7 12h10"/><path d="M7 17h10"/></svg>',
        windows: '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect width="20" height="14" x="2" y="3" rx="2"/><line x1="8" x2="16" y1="21" y2="21"/><line x1="12" x2="12" y1="17" y2="21"/></svg>',
        synology: '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 17a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V9.5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2V17Z"/><path d="M6 13h.01"/><path d="M10 13h.01"/><path d="M14 13h.01"/><path d="M18 13h.01"/></svg>'
    };
    return icons[type] || icons.linux;
}

function updateLastUpdate() {
    document.getElementById('last-update').textContent =
        `Última actualización: ${new Date().toLocaleTimeString('es-EC')}`;
}

async function refreshData() {
    const btn = document.getElementById('refresh-btn');
    btn.style.animation = 'spin 1s linear infinite';

    await loadViewData(currentView);

    setTimeout(() => {
        btn.style.animation = '';
    }, 1000);
}

function startAutoRefresh() {
    if (refreshInterval) clearInterval(refreshInterval);
    refreshInterval = setInterval(() => {
        loadViewData(currentView);
    }, 60000); // Refresh every minute
}

// Add spin animation
const style = document.createElement('style');
style.textContent = '@keyframes spin { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }';
document.head.appendChild(style);
