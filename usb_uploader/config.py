import configparser
import os
import sys

CONFIG_FILE = "config.ini"
DEFAULT_CONFIG = {
    "PACS": {
        "ae_title": "DCM4CHEE",
        "ip_address": "127.0.0.1",
        "port": "11112",
        "local_ae_title": "USB_UPLOADER"
    },
    "APP": {
        "auto_scan": "False",
        "minimize_to_tray": "True",
        "start_minimized": "False"
    }
}

def load_config():
    config = configparser.ConfigParser()
    if os.path.exists(CONFIG_FILE):
        config.read(CONFIG_FILE)
    else:
        config.read_dict(DEFAULT_CONFIG)
        save_config(config)
    return config

def save_config(config):
    with open(CONFIG_FILE, 'w') as configfile:
        config.write(configfile)

def resource_path(relative_path):
    """ Get absolute path to resource, works for dev and for PyInstaller """
    try:
        # PyInstaller creates a temp folder and stores path in _MEIPASS
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")

    return os.path.join(base_path, relative_path)
