import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import threading
import time
import os
import queue
import logging
from datetime import datetime
import configparser
import ctypes
import sys
import winreg

# Import local modules
import database
import dicom_sender
import config as app_config

# Constants
DRIVE_REMOVABLE = 2

# Logging setup
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger("USB_Monitor")

# Global queue for files to upload
upload_queue = queue.Queue()

# Try to import pystray for system tray functionality
try:
    import pystray
    from PIL import Image, ImageDraw
    HAS_TRAY = True
except ImportError:
    HAS_TRAY = False

class USB_Uploader_App:
    def __init__(self, root):
        self.root = root
        self.root.title("USB DICOM Uploader")
        self.root.geometry("650x500")
        
        # intercept close event
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        # Load config
        self.config = app_config.load_config()
        
        # Initialize Database
        database.init_db()

        # GUI Setup
        self.setup_ui()
        
        # Internal State
        self.running = True
        self.last_drives = self.get_removable_drives()
        self.is_minimized = False
        
        # Start Threads
        self.monitor_thread = threading.Thread(target=self.monitor_drives, daemon=True)
        self.monitor_thread.start()
        
        self.worker_thread = threading.Thread(target=self.process_queue, daemon=True)
        self.worker_thread.start()

        # Update loop for GUI
        self.root.after(1000, self.update_status)
        
        # Check autostart
        self.chk_autostart_var.set(self.check_autostart())

        # Tray icon (if available)
        self.tray_icon = None
        if HAS_TRAY:
            self.setup_tray_icon()

    def create_image(self):
        # Generate an image for the tray icon
        width = 64
        height = 64
        color1 = "blue"
        color2 = "white"
        image = Image.new('RGB', (width, height), color1)
        dc = ImageDraw.Draw(image)
        dc.rectangle((width // 2, 0, width, height // 2), fill=color2)
        dc.rectangle((0, height // 2, width // 2, height), fill=color2)
        return image

    def setup_tray_icon(self):
        menu = (pystray.MenuItem('Show', self.show_window), pystray.MenuItem('Exit', self.quit_app))
        image = self.create_image()
        self.tray_icon = pystray.Icon("name", image, "USB DICOM Uploader", menu)

    def show_window(self, icon=None, item=None):
        self.root.after(0, self.root.deiconify)
        self.is_minimized = False

    def hide_window(self):
        self.root.withdraw()
        self.is_minimized = True
        if self.tray_icon and not self.tray_icon.visible:
             threading.Thread(target=self.tray_icon.run, daemon=True).start()

    def quit_app(self, icon=None, item=None):
        self.running = False
        if self.tray_icon:
            self.tray_icon.stop()
        self.root.after(0, self.root.destroy)
        sys.exit()

    def on_close(self):
        # Minimize to tray instead of closing if configured
        if HAS_TRAY and self.config['APP'].getboolean('minimize_to_tray', fallback=True):
             self.hide_window()
        else:
             if messagebox.askokcancel("Quit", "Do you want to quit? (Background monitoring will stop)"):
                 self.quit_app()

    def setup_ui(self):
        # Notebook for Tabs
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill='both', expand=True, padx=10, pady=10)

        # === Monitor Tab ===
        self.tab_monitor = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_monitor, text="Activities")
        
        # Scan Status
        self.lbl_status = ttk.Label(self.tab_monitor, text="Waiting for USB...", font=("Segoe UI", 14))
        self.lbl_status.pack(pady=15)
        
        # Progress Bar
        self.progress = ttk.Progressbar(self.tab_monitor, orient="horizontal", length=500, mode="determinate")
        self.progress.pack(pady=5)
        
        # Manual Actions Frame
        frm_actions = ttk.Frame(self.tab_monitor)
        frm_actions.pack(pady=5)
        
        self.btn_scan = ttk.Button(frm_actions, text="Select Folder Manually", command=self.manual_scan)
        self.btn_scan.pack(side="left", padx=5)
        
        ttk.Button(frm_actions, text="Clear Log", command=lambda: self.txt_log.delete('1.0', tk.END)).pack(side="left", padx=5)
        
        # Log Area
        self.txt_log = tk.Text(self.tab_monitor, height=15, width=80, font=("Consolas", 9))
        self.txt_log.pack(pady=10, padx=10, fill='both', expand=True)

        # === Settings Tab ===
        self.tab_settings = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_settings, text="Settings")
        
        # PACS Settings
        lbl_pacs = ttk.LabelFrame(self.tab_settings, text="Destination PACS Connection")
        lbl_pacs.pack(fill="x", padx=10, pady=10)
        
        grid_opts = {'padx': 5, 'pady': 5, 'sticky': 'w'}
        
        ttk.Label(lbl_pacs, text="AE Title:").grid(row=0, column=0, **grid_opts)
        self.ent_ae = ttk.Entry(lbl_pacs)
        self.ent_ae.insert(0, self.config['PACS']['ae_title'])
        self.ent_ae.grid(row=0, column=1, **grid_opts)
        
        ttk.Label(lbl_pacs, text="IP Address:").grid(row=1, column=0, **grid_opts)
        self.ent_ip = ttk.Entry(lbl_pacs)
        self.ent_ip.insert(0, self.config['PACS']['ip_address'])
        self.ent_ip.grid(row=1, column=1, **grid_opts)
        
        ttk.Label(lbl_pacs, text="Port:").grid(row=2, column=0, **grid_opts)
        self.ent_port = ttk.Entry(lbl_pacs)
        self.ent_port.insert(0, self.config['PACS']['port'])
        self.ent_port.grid(row=2, column=1, **grid_opts)
        
        ttk.Label(lbl_pacs, text="Local AE Title:").grid(row=3, column=0, **grid_opts)
        self.ent_local_ae = ttk.Entry(lbl_pacs)
        self.ent_local_ae.insert(0, self.config['PACS'].get('local_ae_title', 'USB_UPLOADER'))
        self.ent_local_ae.grid(row=3, column=1, **grid_opts)

        self.btn_test = ttk.Button(lbl_pacs, text="Test Connection", command=self.test_connection)
        self.btn_test.grid(row=4, column=1, pady=10)

        # App Settings
        lbl_app = ttk.LabelFrame(self.tab_settings, text="Application Settings")
        lbl_app.pack(fill="x", padx=10, pady=10)
        
        self.chk_autostart_var = tk.BooleanVar()
        self.chk_autostart = ttk.Checkbutton(lbl_app, text="Start with Windows", variable=self.chk_autostart_var, command=self.toggle_autostart)
        self.chk_autostart.pack(anchor="w", padx=10, pady=5)
        
        self.btn_save = ttk.Button(self.tab_settings, text="Save Settings", command=self.save_settings)
        self.btn_save.pack(pady=20)

    def log_message(self, msg):
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.txt_log.insert(tk.END, f"[{timestamp}] {msg}\n")
        self.txt_log.see(tk.END)

    def get_removable_drives(self):
        drives = []
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
            if bitmask & 1:
                drive_path = f"{letter}:\\"
                type_ = ctypes.windll.kernel32.GetDriveTypeW(drive_path)
                if type_ == DRIVE_REMOVABLE:
                    drives.append(drive_path)
            bitmask >>= 1
        return drives

    def monitor_drives(self):
        while self.running:
            try:
                current_drives = self.get_removable_drives()
                new_drives = [d for d in current_drives if d not in self.last_drives]
                
                for drive in new_drives:
                    self.root.after(0, self.log_message, f"USB Detected: {drive}")
                    self.root.after(0, self.lbl_status.config, {"text": f"Scanning {drive}..."})
                    self.scan_directory(drive)
                
                self.last_drives = current_drives
                time.sleep(2)
            except Exception as e:
                pass

    def manual_scan(self):
        folder = filedialog.askdirectory()
        if folder:
            self.log_message(f"Manual scan started: {folder}")
            threading.Thread(target=self.scan_directory, args=(folder,), daemon=True).start()

    def scan_directory(self, folder):
        files_found = 0
        self.root.after(0, self.lbl_status.config, {"text": "Scanning files..."})
        
        for root, dirs, files in os.walk(folder):
            if not self.running: break
            for file in files:
                full_path = os.path.join(root, file)
                # Adding to queue to process
                upload_queue.put(full_path)
                files_found += 1
        
        if files_found > 0:
            self.root.after(0, self.log_message, f"Queued {files_found} files from {folder}")
        else:
            self.root.after(0, self.log_message, f"No files found in {folder}")
            self.root.after(0, self.lbl_status.config, {"text": "Ready"})

    def process_queue(self):
        while self.running:
            try:
                filepath = upload_queue.get(timeout=1)
                filename = os.path.basename(filepath)
                
                self.root.after(0, self.lbl_status.config, {"text": f"Processing {filename}..."})
                
                # Check if file has size > 0
                if os.path.getsize(filepath) == 0:
                     upload_queue.task_done()
                     continue

                # Get DICOM Info
                success_read, info = dicom_sender.get_dicom_file_info(filepath)
                
                if not success_read:
                    # Silent skip non-dicom files to avoid log spam
                    # self.root.after(0, self.log_message, f"Skipped (Not DICOM): {filename}")
                    upload_queue.task_done()
                    continue
                
                sop_uid = info.get('sop_uid')
                if not sop_uid:
                     upload_queue.task_done()
                     continue

                # Check Database
                if database.is_uploaded(sop_uid):
                    self.root.after(0, self.log_message, f"Skipped (Duplicate): {filename}")
                    upload_queue.task_done()
                    continue

                # Send
                pacs_ae = self.config['PACS']['ae_title']
                pacs_ip = self.config['PACS']['ip_address']
                pacs_port = self.config['PACS']['port']
                local_ae = self.config['PACS'].get('local_ae_title', 'USB_UPLOADER')
                
                self.root.after(0, self.lbl_status.config, {"text": f"Sending {filename}..."})
                sent, msg = dicom_sender.send_dicom_file(filepath, pacs_ae, pacs_ip, pacs_port, local_ae)
                
                if sent:
                    database.mark_uploaded(sop_uid, filepath)
                    self.root.after(0, self.log_message, f"SUCCESS: {filename} -> {pacs_ae}")
                else:
                    self.root.after(0, self.log_message, f"ERROR sending {filename}: {msg}")
                
                upload_queue.task_done()
                
            except queue.Empty:
                if self.is_minimized:
                     pass # Do nothing
                else:
                     self.root.after(0, self.lbl_status.config, {"text": "Waiting for USB..."})
            except Exception as e:
                self.root.after(0, self.log_message, f"Worker Error: {e}")

    def test_connection(self):
        pacs_ae = self.ent_ae.get()
        pacs_ip = self.ent_ip.get()
        pacs_port = self.ent_port.get()
        local_ae = self.ent_local_ae.get()
        
        success, msg = dicom_sender.verify_echo(pacs_ae, pacs_ip, pacs_port, local_ae)
        if success:
            messagebox.showinfo("Connection Test", f"Success!\n{msg}")
        else:
            messagebox.showerror("Connection Test", f"Failed!\n{msg}")

    def save_settings(self):
        self.config['PACS']['ae_title'] = self.ent_ae.get()
        self.config['PACS']['ip_address'] = self.ent_ip.get()
        self.config['PACS']['port'] = self.ent_port.get()
        self.config['PACS']['local_ae_title'] = self.ent_local_ae.get()
        app_config.save_config(self.config)
        messagebox.showinfo("Settings", "Configuration Saved!")

    def check_autostart(self):
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_READ)
            value, type = winreg.QueryValueEx(key, "USB_Dicom_Uploader")
            winreg.CloseKey(key)
            return True
        except WindowsError:
            return False

    def toggle_autostart(self):
        if self.chk_autostart_var.get():
            # Add to registry
            try:
                exe_path = sys.executable
                script_path = os.path.abspath(__file__)
                # We need to run pythonw.exe with script
                # Or if customized exe later
                cmd = f'"{exe_path}" "{script_path}"'
                
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_ALL_ACCESS)
                winreg.SetValueEx(key, "USB_Dicom_Uploader", 0, winreg.REG_SZ, cmd)
                winreg.CloseKey(key)
                messagebox.showinfo("Autostart", "Added to Windows Startup!")
            except Exception as e:
                messagebox.showerror("Error", f"Failed to set autostart: {e}")
                self.chk_autostart_var.set(False)
        else:
            # Remove from registry
            try:
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_ALL_ACCESS)
                winreg.DeleteValue(key, "USB_Dicom_Uploader")
                winreg.CloseKey(key)
                messagebox.showinfo("Autostart", "Removed from Windows Startup!")
            except WindowsError:
                pass # Already removed

    def update_status(self):
        q_size = upload_queue.qsize()
        if q_size > 0:
             self.progress['value'] = 0 # Indeterminate look
             self.progress.start(10)
        else:
             self.progress.stop()
        self.root.after(1000, self.update_status)

if __name__ == "__main__":
    root = tk.Tk()
    app = USB_Uploader_App(root)
    root.mainloop()
