import sqlite3
import datetime
import os

DB_FILE = "uploaded_files.db"

def init_db():
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS uploaded_files (
            sop_instance_uid TEXT PRIMARY KEY,
            filename TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    conn.commit()
    conn.close()

def is_uploaded(sop_instance_uid):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute('SELECT 1 FROM uploaded_files WHERE sop_instance_uid = ?', (sop_instance_uid,))
    result = cursor.fetchone()
    conn.close()
    return result is not None

def mark_uploaded(sop_instance_uid, filename):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    try:
        cursor.execute('INSERT OR IGNORE INTO uploaded_files (sop_instance_uid, filename) VALUES (?, ?)', 
                       (sop_instance_uid, filename))
        conn.commit()
    except Exception as e:
        print(f"Error marking uploaded: {e}")
    finally:
        conn.close()
