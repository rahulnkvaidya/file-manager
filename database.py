import sqlite3
import queue
import threading
import time

DB_NAME = "settings.db"

class DatabaseManager:
    _instance = None
    _lock = threading.Lock()

    def __new__(cls, *args, **kwargs):
        if not cls._instance:
            with cls._lock:
                if not cls._instance:
                    cls._instance = super(DatabaseManager, cls).__new__(cls)
        return cls._instance

    def __init__(self):
        if not hasattr(self, 'initialized'):
            self.conn = sqlite3.connect(DB_NAME, check_same_thread=False)
            self.write_queue = queue.Queue()
            self.stop_event = threading.Event()
            self.writer_thread = threading.Thread(target=self._writer)
            self.writer_thread.daemon = True
            self.writer_thread.start()
            self.initialized = True
            self.create_tables()

    def create_tables(self):
        cursor = self.conn.cursor()
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """)
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS file_cache (
            filepath TEXT PRIMARY KEY,
            folder_path TEXT,
            modification_time REAL,
            date_taken REAL
        )
        """)
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS file_metadata (
            filepath TEXT PRIMARY KEY,
            tags TEXT
        )
        """)
        self.conn.commit()

    def _writer(self):
        while not self.stop_event.is_set():
            try:
                query, params = self.write_queue.get(timeout=1)
                if query is None:
                    break
                try:
                    self.conn.execute(query, params)
                    self.conn.commit()
                except sqlite3.Error as e:
                    print(f"Database writer error: {e}") # Or use a logging framework
            except queue.Empty:
                continue

    def execute_write(self, query, params=()):
        self.write_queue.put((query, params))

    def execute_read(self, query, params=()):
        cursor = self.conn.cursor()
        cursor.execute(query, params)
        return cursor.fetchall()

    def close(self):
        self.stop_event.set()
        self.write_queue.put((None, None)) # Sentinel to unblock the writer
        self.writer_thread.join() # Wait for the writer thread to finish
        if self.conn:
            self.conn.close()
            self.conn = None

class Database:
    def __init__(self):
        self.db_manager = DatabaseManager()

    def set_setting(self, key, value):
        query = "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)"
        self.db_manager.execute_write(query, (key, value))

    def get_setting(self, key):
        query = "SELECT value FROM settings WHERE key = ?"
        result = self.db_manager.execute_read(query, (key,))
        return result[0][0] if result else None

    def get_cached_files(self, folder_path):
        query = "SELECT filepath, modification_time, date_taken FROM file_cache WHERE folder_path = ?"
        rows = self.db_manager.execute_read(query, (folder_path,))
        return {row[0]: {'mod_time': row[1], 'date_taken': row[2]} for row in rows}

    def add_file_to_cache(self, filepath, folder_path, mod_time, date_taken):
        dt_timestamp = date_taken.timestamp() if date_taken else None
        query = "INSERT OR REPLACE INTO file_cache (filepath, folder_path, modification_time, date_taken) VALUES (?, ?, ?, ?)"
        self.db_manager.execute_write(query, (filepath, folder_path, mod_time, dt_timestamp))

    def remove_files_from_cache(self, filepaths):
        if not filepaths:
            return
        placeholders = ', '.join('?' for _ in filepaths)
        query = f"DELETE FROM file_cache WHERE filepath IN ({placeholders})"
        self.db_manager.execute_write(query, filepaths)

    def get_tags(self, filepath):
        query = "SELECT tags FROM file_metadata WHERE filepath = ?"
        result = self.db_manager.execute_read(query, (filepath,))
        return result[0][0] if result else ""

    def set_tags(self, filepath, tags):
        query = "INSERT OR REPLACE INTO file_metadata (filepath, tags) VALUES (?, ?)"
        self.db_manager.execute_write(query, (filepath, tags))

    def clear_file_cache(self):
        self.db_manager.execute_write("DELETE FROM file_cache")
        self.db_manager.execute_write("DELETE FROM file_metadata")

    def close(self):
        # The singleton DatabaseManager's close method should be called explicitly
        # at the end of the application's lifecycle, not here.
        pass

    def execute(self, query, params=()):
        # This method is for convenience, for example, in the search functionality
        return self.db_manager.execute_read(query, params)
