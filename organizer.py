import os
import shutil
import hashlib
from datetime import datetime
from PIL import Image
from PIL.ExifTags import TAGS

class Organizer:
    def __init__(self, log_callback=print):
        self.log = log_callback
        self.image_extensions = ('.png', '.jpg', '.jpeg', '.gif', '.bmp', '.tiff', '.psd')
        self.video_extensions = ('.mp4', '.avi', '.mov', '.mkv')
        self.project_extensions = ('.ai', '.indd', '.prproj', '.aep')
        self.document_extensions = ('.pdf', '.doc', '.docx', '.xls', '.xlsx')
        self.all_extensions = self.image_extensions + self.video_extensions + self.project_extensions + self.document_extensions

    def get_file_hash(self, filepath):
        hasher = hashlib.md5()
        try:
            with open(filepath, 'rb') as f:
                buf = f.read()
                hasher.update(buf)
            return hasher.hexdigest()
        except IOError as e:
            self.log(f"Error reading file for hashing {filepath}: {e}")
            return None

    def get_date_taken(self, filepath):
        # For images that support EXIF
        if filepath.lower().endswith(('.jpg', '.jpeg', '.tiff')):
            try:
                with Image.open(filepath) as img:
                    exif_data = img._getexif()
                    if exif_data:
                        for tag, value in exif_data.items():
                            tag_name = TAGS.get(tag, tag)
                            if tag_name == 'DateTimeOriginal':
                                return datetime.strptime(value, '%Y:%m:%d %H:%M:%S')
            except Exception:
                pass  # Will use fallback

        try:
            mod_time = os.path.getmtime(filepath)
            return datetime.fromtimestamp(mod_time)
        except Exception as e:
            self.log(f"Could not get modification time for {filepath}: {e}")
            return datetime.now() # Fallback to current time

    def organize_files(self, src_dir, dest_dir, files_to_process, progress_callback, album_name=None, folder_structure="YMD", pdf_dest_dir=None, stop_event=None):
        if not src_dir or not dest_dir:
            self.log("Error: Source or destination directory not set.")
            return 0, 0, 0, 0, []

        # Check if destination is inside source
        real_src_path = os.path.realpath(src_dir)
        real_dest_path = os.path.realpath(dest_dir)

        if real_dest_path.startswith(real_src_path):
            self.log("Error: Destination folder cannot be the same as or inside the source folder.")
            return 0, 0, 0, 0, []

        hashes = {}
        duplicates_dir = os.path.join(dest_dir, "duplicates")
        total_files = len(files_to_process)
        processed_count, moved_count, duplicate_count, error_count = 0, 0, 0, 0
        planned_moves = []

        for filepath in files_to_process:
            if stop_event and stop_event.is_set():
                return processed_count, moved_count, duplicate_count, error_count, planned_moves
            processed_count += 1
            filename = os.path.basename(filepath)
            progress_callback((processed_count / total_files) * 100)

            if not os.path.exists(filepath):
                self.log(f"Skipping: '{filename}' no longer exists.")
                error_count += 1
                continue

            try:
                file_hash = self.get_file_hash(filepath)
                if not file_hash:
                    error_count += 1
                    continue

                if file_hash in hashes:
                    self.log(f"Duplicate: '{filename}' is a duplicate of '{os.path.basename(hashes[file_hash])}'.")
                    duplicate_count += 1
                    if not os.path.exists(duplicates_dir):
                        os.makedirs(duplicates_dir)
                    shutil.move(filepath, os.path.join(duplicates_dir, filename))
                    planned_moves.append((filepath, os.path.join(duplicates_dir, filename), "duplicate"))
                    continue

                hashes[file_hash] = filepath
                date = self.get_date_taken(filepath)

                if pdf_dest_dir and filepath.lower().endswith('.pdf'):
                    base_dest_dir = pdf_dest_dir
                else:
                    base_dest_dir = os.path.join(dest_dir, album_name) if album_name else dest_dir

                if folder_structure == "YMD":
                    new_dir = os.path.join(base_dest_dir, str(date.year), f"{date.month:02d}", f"{date.day:02d}")
                else: # YM
                    new_dir = os.path.join(base_dest_dir, str(date.year), f"{date.month:02d}")

                new_filepath = os.path.join(new_dir, filename)

                self.log(f"Move: '{filename}' -> {new_filepath}")
                moved_count += 1
                planned_moves.append((filepath, new_filepath, "move"))

                if not os.path.exists(new_dir):
                    os.makedirs(new_dir)
                shutil.move(filepath, new_filepath)

            except Exception as e:
                self.log(f"Error: Could not process '{filename}': {e}")
                error_count += 1
        
        return total_files, moved_count, duplicate_count, error_count, planned_moves

    def delete_empty_folders(self, src_dir):
        for dirpath, dirnames, filenames in os.walk(src_dir, topdown=False):
            if not dirnames and not filenames:
                try:
                    os.rmdir(dirpath)
                    self.log(f"Removed empty folder: {dirpath}")
                except OSError as e:
                    self.log(f"Error removing folder {dirpath}: {e}")

    def move_file(self, src_path, dest_dir):
        try:
            # Ensure destination directory exists
            os.makedirs(dest_dir, exist_ok=True)
            dest_path = os.path.join(dest_dir, os.path.basename(src_path))
            shutil.move(src_path, dest_path)
            self.log(f"Moved '{src_path}' to '{dest_path}'")
            return True
        except Exception as e:
            self.log(f"Error moving '{src_path}' to '{dest_dir}': {e}")
            return False
