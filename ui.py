import os
import threading
from tkinter import Tk, Button, Label, filedialog, Text, END, Frame, Checkbutton, BooleanVar, Canvas, Scrollbar, messagebox, Menu, Entry, StringVar, Toplevel, Scale, PanedWindow, simpledialog
from tkinter.ttk import Progressbar, Separator, Notebook, Treeview
from PIL import Image, ImageTk
from datetime import datetime
from database import Database, DatabaseManager
from organizer import Organizer

import fitz

import subprocess

class ScrollableFrame(Frame):
    """A scrollable frame that contains widgets."""
    def __init__(self, container, *args, **kwargs):
        super().__init__(container, *args, **kwargs)
        canvas = Canvas(self)
        scrollbar = Scrollbar(self, orient="vertical", command=canvas.yview)
        self.scrollable_frame = Frame(canvas)

        self.scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(
                scrollregion=canvas.bbox("all")
            )
        )

        canvas_window = canvas.create_window((0, 0), window=self.scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)

        # Make the inner frame expand with the canvas width
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(canvas_window, width=e.width))

        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

class AppUI:
    def __init__(self, root):
        self.root = root
        self.db_manager = DatabaseManager()
        self.db = Database()
        self.root.title("Photo & File Organizer")
        self.root.geometry("1280x800")
        if os.name == 'nt':  # Windows
            self.root.state('zoomed')
        else:  # Linux/macOS
            self.root.attributes('-zoomed', True)

        # --- Models ---
        self.use_album_name = BooleanVar(value=False)
        self.delete_empty_folders_var = BooleanVar(value=False)
        self.folder_structure = StringVar(value=self.db.get_setting('folder_structure') or "YMD")
        self.search_term = StringVar()
        self.search_term.trace_add("write", self.filter_thumbnails_on_search)
        
        self.current_source_page = 0
        self.current_dest_page = 0 # Reintroduce for destination gallery
        self.items_per_page = 36 # Display 36 thumbnails per page
        self.source_files_by_date_cache = {}
        self.dest_files_by_date_cache = {} # Reintroduce for destination gallery
        self.stop_event = threading.Event()
        self.dest_thumbnail_size = (128, 128)
        self.zoom_level = 1.0
        self.preview_canvas = None


        # --- UI Setup ---
        self.create_menu()

        self.src_dir = self.db.get_setting('last_source_dir') or ""
        self.dest_dir = self.db.get_setting('last_dest_dir') or ""
        self.pdf_dest_dir = self.db.get_setting('last_pdf_dest_dir') or ""
        self.thumbnail_size = (128, 128)
        self.thumbnails = {} # Cache for PhotoImage objects
        self.selected_files = set() # For bulk selection
        self.files_to_process = [] # Initialize files_to_process
        self._dragged_filepath = None # For drag and drop functionality

        # --- Bottom Progress Bar ---
        bottom_frame = Frame(root, padx=10, pady=5)
        bottom_frame.pack(side="bottom", fill="x")
        self.status_label = Label(bottom_frame, text="Welcome! Select a destination folder to begin.", anchor='w')
        self.status_label.pack(side="left")
        self.progress = Progressbar(bottom_frame, orient="horizontal", length=100, mode="determinate")
        self.progress.pack(side="left", fill="x", expand=True, padx=5)

        # Log Frame
        log_frame = Frame(root, padx=10, pady=10)
        log_frame.pack(side="bottom", fill="x")
        self.log_text = Text(log_frame, wrap="word", height=5) # Smaller height
        self.log_text.pack(fill="both", expand=True)
        self.log = lambda message: self.log_text.insert(END, message + "\n") or self.log_text.see(END)

        self.organizer = Organizer(log_callback=self.log)
        self.all_extensions = self.organizer.all_extensions # Now organizer is initialized

        # --- Main Frame (takes the rest of the space) ---
        main_frame = Frame(root, padx=10, pady=10)
        main_frame.pack(fill="both", expand=True)

        # --- Paned Window ---
        paned_window = PanedWindow(main_frame, orient="horizontal")
        paned_window.pack(fill="both", expand=True)

        # --- Left Pane (Folder Tree) ---
        left_pane = Frame(paned_window, bd=2, relief="groove")
        paned_window.add(left_pane, width=250)

        self.dest_gallery_tree = Treeview(left_pane)
        self.dest_gallery_tree.pack(fill="both", expand=True)

        dest_tree_scroll = Scrollbar(left_pane, orient="vertical", command=self.dest_gallery_tree.yview)
        dest_tree_scroll.pack(side="right", fill="y")
        self.dest_gallery_tree.configure(yscrollcommand=dest_tree_scroll.set)

        self.dest_gallery_tree.heading("#0", text="Destination Folders", anchor="w")
        self.dest_gallery_tree.bind("<<TreeviewSelect>>", self.on_dest_gallery_folder_select)
        self.populate_folder_tree(self.dest_dir, self.dest_gallery_tree)

        # --- Right Pane ---
        right_pane = PanedWindow(paned_window, orient="vertical")
        paned_window.add(right_pane)

        # --- Top Right Pane (Gallery & Co) ---
        top_right_pane = Frame(right_pane)
        right_pane.add(top_right_pane, weight=3) # Give more weight to the gallery

        # --- Search Bar ---
        search_frame = Frame(top_right_pane)
        search_frame.pack(fill="x", pady=5)
        Label(search_frame, text="Search:").pack(side="left", padx=5)
        self.dest_gallery_search_term = StringVar()
        search_entry = Entry(search_frame, textvariable=self.dest_gallery_search_term, width=30)
        search_entry.pack(side="left", padx=5)
        search_button = Button(search_frame, text="Search", command=self.filter_dest_gallery)
        search_button.pack(side="left", padx=5)

        # --- Tag Frame ---
        tag_frame = Frame(top_right_pane)
        tag_frame.pack(fill="x", pady=5)
        Label(tag_frame, text="Tags:").pack(side="left", padx=5)
        self.tag_entry = Entry(tag_frame, width=50)
        self.tag_entry.pack(side="left", padx=5)
        self.btn_save_tags = Button(tag_frame, text="Save Tags", state="disabled", command=self.save_tags)
        self.btn_save_tags.pack(side="left", padx=5)

        # --- Destination Gallery (Content) ---
        dest_gallery_frame = Frame(top_right_pane)
        dest_gallery_frame.pack(fill="both", expand=True)
        dest_gallery_frame.grid_rowconfigure(0, weight=1)
        dest_gallery_frame.grid_columnconfigure(0, weight=1)

        self.dest_gallery = ScrollableFrame(dest_gallery_frame)
        self.dest_gallery.pack(fill="both", expand=True)
        self.dest_gallery.bind("<Configure>", self.on_gallery_resize)

        dest_pagination_frame = Frame(dest_gallery_frame)
        dest_pagination_frame.pack(fill="x", pady=5)
        self.btn_prev_dest = Button(dest_pagination_frame, text="<< Previous", command=lambda: self.change_page(-1, is_dest=True))
        self.btn_prev_dest.pack(side="left", padx=5)
        self.lbl_page_dest = Label(dest_pagination_frame, text="Page 1 / 1")
        self.lbl_page_dest.pack(side="left", padx=5)
        self.btn_next_dest = Button(dest_pagination_frame, text="Next >>", command=lambda: self.change_page(1, is_dest=True))
        self.btn_next_dest.pack(side="left", padx=5)

        # --- Zoom Controls ---
        zoom_frame = Frame(dest_pagination_frame)
        zoom_frame.pack(side="right", padx=5)
        Label(zoom_frame, text="Zoom:").pack(side="left")
        self.zoom_slider = Scale(zoom_frame, from_=50, to=200, orient="horizontal", command=self.on_zoom_change)
        self.zoom_slider.set(100)
        self.zoom_slider.pack(side="left")

        # --- Bottom Right Pane (Preview) ---
        bottom_right_pane = Frame(right_pane, bd=2, relief="groove")
        right_pane.add(bottom_right_pane, weight=1) # Less weight for the preview
        self.preview_canvas = Canvas(bottom_right_pane, bg='black')
        self.preview_canvas.pack(fill='both', expand=True)

        if self.dest_dir:
            self._scan_and_process_thread_dest_gallery(self.dest_dir)
        else:
            self.select_dest_dir() # Prompt user to select destination if not set

    def filter_thumbnails_on_search(self, *args):
        search_term = self.search_term.get().lower()

        if not hasattr(self, 'source_files_by_date_cache'):
            return

        if not search_term:
            self._display_thumbnails()
            return

        filtered_files_by_date = {}
        matching_filepaths_by_tag = set()

        rows = self.db.execute("SELECT filepath FROM file_metadata WHERE tags LIKE ?", (f'%{search_term}%',))
        for row in rows:
            matching_filepaths_by_tag.add(row[0])

        active_cache = self.source_files_by_date_cache

        for grouping_key, files_info in active_cache.items():
            filtered_files = []
            for filepath, is_duplicate_in_scan in files_info:
                if search_term in os.path.basename(filepath).lower() or filepath in matching_filepaths_by_tag:
                    filtered_files.append((filepath, is_duplicate_in_scan))
            if filtered_files:
                if grouping_key not in filtered_files_by_date:
                    filtered_files_by_date[grouping_key] = []
                filtered_files_by_date[grouping_key].extend(filtered_files)
        
        self._display_filtered_thumbnails(filtered_files_by_date, self.source_gallery)

    def select_src_dir(self):
        path = filedialog.askdirectory()
        if path:
            self.src_dir = path
            self.db.set_setting('last_source_dir', path)
            self.log(f"Source directory set to: {path}")
            self.load_files_and_thumbnails()

    def select_dest_dir(self):
        path = filedialog.askdirectory()
        if path:
            self.dest_dir = path
            self.db.set_setting('last_dest_dir', path)
            self.log(f"Destination directory set to: {path}")
            self._scan_and_process_thread_dest_gallery(path)
            self.populate_folder_tree(path, self.dest_gallery_tree)

    def select_pdf_dest_dir(self):
        path = filedialog.askdirectory()
        if path:
            self.pdf_dest_dir = path
            self.db.set_setting('last_pdf_dest_dir', path)
            self.log(f"PDF Destination directory set to: {path}")

    def load_files_and_thumbnails(self):
        self.log("Load/Refresh Files clicked, but is not implemented yet.")
        
    def update_status(self, message):
        self.status_label.config(text=message)

    def create_menu(self):
        menubar = Menu(self.root)
        self.root.config(menu=menubar)

        # File Menu
        file_menu = Menu(menubar, tearoff=0)
        menubar.add_cascade(label="File", menu=file_menu)
        file_menu.add_command(label="Select Source Folder...", command=self.select_src_dir)
        file_menu.add_command(label="Load/Refresh Files", command=self.load_files_and_thumbnails)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self.root.quit)

        # Settings Menu
        settings_menu = Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Settings", menu=settings_menu)
        settings_menu.add_command(label="Select Destination Folder...", command=self.select_dest_dir)
        settings_menu.add_command(label="Select PDF Destination...", command=self.select_pdf_dest_dir)
        settings_menu.add_separator()
        settings_menu.add_checkbutton(label="Use folder name as album", variable=self.use_album_name)
        settings_menu.add_checkbutton(label="Delete empty source folders", variable=self.delete_empty_folders_var)
        settings_menu.add_separator()

        structure_menu = Menu(settings_menu, tearoff=0)
        settings_menu.add_cascade(label="Folder Structure", menu=structure_menu)
        structure_menu.add_radiobutton(label="Year / Month / Day", value="YMD", variable=self.folder_structure, command=self.save_folder_structure_setting)
        structure_menu.add_radiobutton(label="Year / Month", value="YM", variable=self.folder_structure, command=self.save_folder_structure_setting)

        settings_menu.add_separator()
        settings_menu.add_command(label="Clear File Cache...", command=self.clear_cache)

        # Help Menu
        help_menu = Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Help", menu=help_menu)
        help_menu.add_command(label="About...", command=self.show_about)

        # Gallery Menu
        # Removed as Destination Gallery is now the home page

    def add_tag_dialog(self, filepath):
        new_tag = simpledialog.askstring("Add Tag", "Enter a new tag:")
        if new_tag:
            current_tags = self.db.get_tags(filepath)
            if current_tags:
                new_tags = current_tags + ", " + new_tag
            else:
                new_tags = new_tag
            self.db.set_tags(filepath, new_tags)
            self.log(f"Added tag ''{new_tag}'' to {os.path.basename(filepath)}")

    def show_image_preview(self, files, current_index, preview_window=None, zoom_level=None):
        # This method will now display the preview in the canvas, not a new window.
        filepath = files[current_index]
        try:
            img = Image.open(filepath)
            
            # Fit image to canvas
            canvas_width = self.preview_canvas.winfo_width()
            canvas_height = self.preview_canvas.winfo_height()
            if canvas_width <= 1 or canvas_height <= 1:
                # Canvas not yet realized, use some default size
                canvas_width, canvas_height = 400, 300

            img.thumbnail((canvas_width, canvas_height), Image.LANCZOS)
            photo_img = ImageTk.PhotoImage(img)
            
            self._update_preview_ui(photo_img, filepath)

        except Exception as e:
            self.clear_preview(f"Cannot preview image.\nError: {e}")

    def on_zoom_change(self, value):
        new_size = int(128 * (int(value) / 100))
        self.dest_thumbnail_size = (new_size, new_size)
        self._display_dest_thumbnails()

    def open_destination_gallery(self):
        if not self.dest_dir:
            self.select_dest_dir()
            if not self.dest_dir: # Check again if the user cancelled the dialog
                return

        gallery_window = Toplevel(self.root)
        gallery_window.title("Destination Gallery")
        if os.name == 'nt':
            gallery_window.state('zoomed')
        else:
            gallery_window.attributes('-zoomed', True)

        # --- Paned Window ---
        paned_window = PanedWindow(gallery_window, orient="horizontal")
        paned_window.pack(fill="both", expand=True)

        # --- Left Pane (Folder Tree) ---
        left_pane = Frame(paned_window, bd=2, relief="groove")
        paned_window.add(left_pane, width=250)

        self.dest_gallery_tree = Treeview(left_pane)
        self.dest_gallery_tree.pack(fill="both", expand=True)

        dest_tree_scroll = Scrollbar(left_pane, orient="vertical", command=self.dest_gallery_tree.yview)
        dest_tree_scroll.pack(side="right", fill="y")
        self.dest_gallery_tree.configure(yscrollcommand=dest_tree_scroll.set)

        self.dest_gallery_tree.heading("#0", text="Destination Folders", anchor="w")
        self.dest_gallery_tree.bind("<<TreeviewSelect>>", self.on_dest_gallery_folder_select)
        self.populate_folder_tree(self.dest_dir, self.dest_gallery_tree)

        # --- Right Pane (Gallery) ---
        right_pane = Frame(paned_window, bd=2, relief="groove")
        paned_window.add(right_pane)

        # --- Search Bar ---
        search_frame = Frame(right_pane)
        search_frame.pack(fill="x", pady=5)
        Label(search_frame, text="Search:").pack(side="left", padx=5)
        self.dest_gallery_search_term = StringVar()
        search_entry = Entry(search_frame, textvariable=self.dest_gallery_search_term, width=30)
        search_entry.pack(side="left", padx=5)
        search_button = Button(search_frame, text="Search", command=self.filter_dest_gallery)
        search_button.pack(side="left", padx=5)

        # --- Destination Gallery (Content) ---
        dest_gallery_frame = Frame(right_pane)
        dest_gallery_frame.pack(fill="both", expand=True)
        dest_gallery_frame.grid_rowconfigure(0, weight=1)
        dest_gallery_frame.grid_columnconfigure(0, weight=1)

        self.dest_gallery = ScrollableFrame(dest_gallery_frame)
        self.dest_gallery.pack(fill="both", expand=True)
        self.dest_gallery.bind("<Configure>", self.on_gallery_resize)

        dest_pagination_frame = Frame(dest_gallery_frame)
        dest_pagination_frame.pack(fill="x", pady=5)
        self.btn_prev_dest = Button(dest_pagination_frame, text="<< Previous", command=lambda: self.change_page(-1, is_dest=True))
        self.btn_prev_dest.pack(side="left", padx=5)
        self.lbl_page_dest = Label(dest_pagination_frame, text="Page 1 / 1")
        self.lbl_page_dest.pack(side="left", padx=5)
        self.btn_next_dest = Button(dest_pagination_frame, text="Next >>", command=lambda: self.change_page(1, is_dest=True))
        self.btn_next_dest.pack(side="left", padx=5)

        # --- Zoom Controls ---
        zoom_frame = Frame(dest_pagination_frame)
        zoom_frame.pack(side="right", padx=5)
        Label(zoom_frame, text="Zoom:").pack(side="left")
        self.zoom_slider = Scale(zoom_frame, from_=50, to=200, orient="horizontal", command=self.on_zoom_change)
        self.zoom_slider.set(100)
        self.zoom_slider.pack(side="left")

        self._scan_and_process_thread__dest_gallery(self.dest_dir)

    def show_about(self):
        messagebox.showinfo("About Photo & File Organizer", "Version 1.0\n\nCreated to help you organize your photos and files with ease.")

    def on_dest_gallery_folder_select(self, event):
        selected_items = self.dest_gallery_tree.selection()
        if selected_items:
            item_id = selected_items[0]
            # The full path is stored in the 'values' of the treeview item
            folder_path = self.dest_gallery_tree.item(item_id, 'values')[0]
            self.log(f"Selected destination folder: {folder_path}")
            self._scan_and_process_thread_dest_gallery(folder_path)

    def filter_dest_gallery(self):
        self.log("Search in destination gallery is not implemented yet.")

    def on_gallery_resize(self, event):
        # This is a placeholder.
        # In the future, this could be used to recalculate thumbnail columns.
        pass

    def update_progress(self, value):
        self.progress.config(value=value)

    def enable_buttons(self):
        # This is a placeholder
        pass

    def _display_dest_thumbnails(self):
        gallery_widget = self.dest_gallery
        files_by_date = self.dest_files_by_date_cache
        page_label = self.lbl_page_dest
        prev_btn = self.btn_prev_dest
        next_btn = self.btn_next_dest
        
        frame = gallery_widget.scrollable_frame
        for widget in frame.winfo_children():
            widget.destroy()

        frame.update_idletasks()
        cols = max(1, frame.winfo_width() // (self.dest_thumbnail_size[0] + 20))
        
        all_files = []
        for key in sorted(files_by_date.keys(), reverse=True):
            all_files.extend(files_by_date[key])
            
        current_page = self.current_dest_page
        start_index = current_page * self.items_per_page
        end_index = start_index + self.items_per_page
        page_files = all_files[start_index:end_index]
        
        total_items = len(all_files)
        total_pages = max(1, (total_items + self.items_per_page - 1) // self.items_per_page)
        page_label.config(text=f"Page {current_page + 1} / {total_pages}")

        prev_btn.config(state="normal" if current_page > 0 else "disabled")
        next_btn.config(state="normal" if current_page < total_pages - 1 else "disabled")

        row_cursor = 0
        col_cursor = 0
        for filepath, is_duplicate_in_scan in page_files:
            thumb_frame = Frame(frame, bd=2, relief="flat")
            thumb_frame.grid(row=row_cursor, column=col_cursor, padx=5, pady=5)
            
            try:
                if filepath.lower().endswith('.pdf'):
                    self.thumbnails[filepath] = self._create_pdf_thumbnail(filepath)
                else:
                    img = Image.open(filepath)
                    img.thumbnail(self.dest_thumbnail_size)
                    self.thumbnails[filepath] = ImageTk.PhotoImage(img)
                
                if self.thumbnails[filepath]:
                    thumb_button = Button(thumb_frame, image=self.thumbnails[filepath], 
                                          command=lambda f=filepath: self.on_thumbnail_click(f))
                    thumb_button.pack()
                else:
                    raise ValueError("Thumbnail creation failed")

            except Exception:
                placeholder = Frame(thumb_frame, width=self.dest_thumbnail_size[0], height=self.dest_thumbnail_size[1], bg="grey")
                placeholder.pack()
                filename_label = Label(placeholder, text=os.path.basename(filepath), fg="white", bg="grey", wraplength=self.dest_thumbnail_size[0]-10)
                filename_label.pack(expand=True, fill='both', padx=5)


            col_cursor += 1
            if col_cursor >= cols:
                col_cursor = 0
                row_cursor += 1
        
        self.log("Destination thumbnail loading complete.")
        self.update_status("Ready.")

    def change_page(self, delta, is_dest=False):
        self.log("Paging is not implemented yet.")

    def populate_folder_tree(self, path, treeview):
        for item in treeview.get_children():
            treeview.delete(item)

        if not os.path.isdir(path):
            return

        def insert_item(parent, text, abspath):
            # Insert item and store full path in values
            item = treeview.insert(parent, 'end', text=text, values=[abspath], open=False)
            return item

        def process_directory(parent_id, current_path):
            try:
                for item_name in sorted(os.listdir(current_path)):
                    abspath = os.path.join(current_path, item_name)
                    if os.path.isdir(abspath):
                        child_id = insert_item(parent_id, item_name, abspath)
                        # To make it faster, don't recursively populate everything at start
                        # Just add a dummy item so it can be expanded
                        treeview.insert(child_id, 'end', text='loading...')
            except OSError:
                pass # Ignore permission errors

        root_id = insert_item('', path, path)
        process_directory(root_id, path)

        def on_treeview_expand(event):
            item_id = treeview.focus()
            if treeview.get_children(item_id):
                # Clear the dummy 'loading...' item
                if treeview.item(treeview.get_children(item_id)[0], 'text') == 'loading...':
                    treeview.delete(treeview.get_children(item_id)[0])
                    folder_path = treeview.item(item_id, 'values')[0]
                    process_directory(item_id, folder_path)

        treeview.bind('<<TreeviewOpen>>', on_treeview_expand)

    def clear_cache(self):
        if messagebox.askyesno("Confirm Clear Cache", "Are you sure you want to clear the entire file cache?\nThis will force a full re-scan of your source folder next time."):
            try:
                self.db.clear_file_cache()
                self.log("File cache has been cleared.")
                if self.src_dir:
                    self.load_files_and_thumbnails()
            except Exception as e:
                messagebox.showerror("Error", f"Could not clear cache: {e}")

    def save_folder_structure_setting(self):
        self.db.set_setting('folder_structure', self.folder_structure.get())
        self.log(f"Folder structure set to: {self.folder_structure.get()}")

    def on_thumbnail_click(self, filepath, event=None):
        if event and event.num == 2: # Double click
            if filepath.lower().endswith(self.organizer.video_extensions):
                self.play_video(filepath)
            else:
                self._open_file_with_default_app(filepath)
            return

        # Handle single click for preview
        if os.path.exists(filepath):
            if filepath.lower().endswith(self.organizer.image_extensions):
                folder_path = os.path.dirname(filepath)
                files = [os.path.join(folder_path, f) for f in os.listdir(folder_path) if f.lower().endswith(self.organizer.image_extensions)]
                current_index = files.index(filepath)
                self.show_image_preview(files, current_index)
            elif filepath.lower().endswith('.pdf'):
                self.display_pdf_preview(filepath)
            else:
                self.clear_preview("Cannot preview this file type.")
        
        # Load tags for the selected file
        self.current_selected_filepath = filepath
        tags = self.db.get_tags(filepath)
        self.tag_entry.delete(0, END)
        self.tag_entry.insert(0, tags)
        self.btn_save_tags.config(state="normal")

    def save_tags(self):
        if hasattr(self, 'current_selected_filepath') and self.current_selected_filepath:
            tags = self.tag_entry.get()
            self.db.set_tags(self.current_selected_filepath, tags)
            self.log(f"Saved tags for {os.path.basename(self.current_selected_filepath)}")

    def play_video(self, filepath):
        self._open_file_with_default_app(filepath)

    def clear_preview(self, message=""):
        self.preview_canvas.delete("all")
        if message:
            self.preview_canvas.create_text(10, 10, anchor='nw', text=message, fill="white")

    def _update_preview_ui(self, photo_img, filepath):
        self.preview_canvas.delete("all")
        self.preview_canvas.create_image(0, 0, anchor='nw', image=photo_img)
        self.preview_canvas.image = photo_img # Keep a reference

    def display_pdf_preview(self, filepath):
        self.clear_preview("Loading PDF...")
        thread = threading.Thread(target=self._load_and_display_pdf_thread, args=(filepath,))
        thread.daemon = True
        thread.start()

    def _load_and_display_pdf_thread(self, filepath):
        try:
            w, h = self.preview_canvas.winfo_width(), self.preview_canvas.winfo_height()
            if w <= 1 or h <= 1: w, h = 400, 400 

            doc = fitz.open(filepath)
            page = doc.load_page(0) # Load first page
            pix = page.get_pixmap(matrix=fitz.Matrix(w/page.rect.width, h/page.rect.height)) # Scale to fit
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            photo_img = ImageTk.PhotoImage(img)
            
            self.root.after(0, self._update_preview_ui, photo_img, filepath)
        except Exception as e:
            self.root.after(0, self.clear_preview, f"Cannot preview PDF.\nError: {e}")

    def _open_file_with_default_app(self, filepath):
        self.log(f"Attempting to open file: {filepath}")
        try:
            if os.path.exists(filepath):
                if os.name == 'nt':  # Windows
                    os.startfile(filepath)
                    self.log(f"Opened {filepath} using os.startfile.")
                elif os.uname().sysname == 'Darwin':  # macOS
                    subprocess.call(('open', filepath))
                    self.log(f"Opened {filepath} using 'open' command.")
                else:  # Linux
                    subprocess.call(('xdg-open', filepath))
                    self.log(f"Opened {filepath} using 'xdg-open' command.")
            else:
                self.log(f"Error: File not found - {filepath}")
        except Exception as e:
            self.log(f"Error opening file {filepath}: {e}")

    

    

    

    def _scan_and_process_thread_dest_gallery(self, folder_path):
        thread_id = threading.get_ident()
        self.log(f"T-{thread_id}: Scan thread started for destination gallery {folder_path}")

        try:
            self.root.after(0, self.update_status, "Counting destination files...")
            total_files = 0
            files_to_scan = []

            for root_dir, _, filenames in os.walk(folder_path):
                if self.stop_event.is_set():
                    self.log("Scan stopped by user.")
                    return
                for filename in filenames:
                    if filename.lower().endswith(self.organizer.all_extensions):
                        files_to_scan.append(os.path.join(root_dir, filename))
            total_files = len(files_to_scan)

            self.log(f"T-{thread_id}: Counted {total_files} destination files.")
            self.root.after(0, self.progress.config, {"maximum": total_files, "value": 0})

            if total_files == 0:
                self.root.after(0, self.update_status, "No files found in destination.")
                self.root.after(0, self.progress.config, {"value": 0})
                self.root.after(0, lambda: [w.destroy() for w in self.dest_gallery.scrollable_frame.winfo_children()])
                self.dest_files_by_date_cache = {} # Clear cache if no files found
                self.root.after(0, self._display_dest_thumbnails) # Refresh display
                return

            self.root.after(0, self.update_status, "Scanning destination files...")
            files_by_date = {}
            all_files_on_disk = set()
            processed_count = 0
            cached_files = self.db.get_cached_files(folder_path) 
            self.log(f"T-{thread_id}: Fetched {len(cached_files)} cached files for destination.")

            for filepath in files_to_scan:
                if self.stop_event.is_set():
                    self.log("Scan stopped by user.")
                    return
                processed_count += 1
                filename = os.path.basename(filepath)
                all_files_on_disk.add(filepath)

                percent = int((processed_count / total_files) * 100)
                self.root.after(0, self.update_progress, processed_count)
                if processed_count % 10 == 0: # Throttle status updates
                    self.root.after(0, self.update_status, f"Scanning destination ({percent}%): {filename}")
                
                try:
                    mod_time = os.path.getmtime(filepath)
                    cached_info = cached_files.get(filepath)
                    if cached_info is None or mod_time > cached_info['mod_time']:
                        date_taken = self.organizer.get_date_taken(filepath)
                        self.db.add_file_to_cache(filepath, folder_path, mod_time, date_taken)
                        date_key = date_taken.date()
                    else:
                        date_key = datetime.fromtimestamp(cached_info['date_taken']).date()

                    folder_structure_setting = self.folder_structure.get()
                    if folder_structure_setting == "YM":
                        grouping_key = (date_key.year, date_key.month)
                    else: # YMD
                        grouping_key = date_key

                    if grouping_key not in files_by_date:
                        files_by_date[grouping_key] = []
                    files_by_date[grouping_key].append((filepath, False)) # No duplicate check for dest gallery
                except Exception as e:
                    self.log(f"T-{thread_id}: Error processing {filename}: {e}")

            deleted_files = set(cached_files.keys()) - all_files_on_disk
            if deleted_files:
                self.log(f"T-{thread_id}: Removing {len(deleted_files)} deleted files from destination cache.")
                self.db.remove_files_from_cache(list(deleted_files))

            self.log(f"T-{thread_id}: Processing finished.")
            
            self.dest_files_by_date_cache = files_by_date
            self.current_dest_page = 0

            self.root.after(0, self._display_dest_thumbnails)
            self.root.after(0, self.enable_buttons)

        except Exception as e:
            self.log(f"T-{thread_id}: A critical error occurred in the scanning thread: {e}")
            self.root.after(0, self.enable_buttons)

    def _create_pdf_thumbnail(self, filepath):
        try:
            doc = fitz.open(filepath)
            page = doc.load_page(0)
            pix = page.get_pixmap()
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            img.thumbnail(self.thumbnail_size)
            return ImageTk.PhotoImage(img)
        except Exception as e:
            self.log(f"Error creating PDF thumbnail for {filepath}: {e}")
            return None

    def _display_thumbnails(self):
        gallery_widget = self.source_gallery
        files_by_date = self.source_files_by_date_cache
        page_label = self.lbl_page_source
        prev_btn = self.btn_prev_source
        next_btn = self.btn_next_source
        
        frame = gallery_widget.scrollable_frame
        for widget in frame.winfo_children():
            widget.destroy()

        frame.update_idletasks()
        cols = max(1, frame.winfo_width() // (self.thumbnail_size[0] + 20))
        
        all_files = []
        for key in sorted(files_by_date.keys(), reverse=True):
            all_files.extend(files_by_date[key])
            
        current_page = self.current_source_page
        start_index = current_page * self.items_per_page
        end_index = start_index + self.items_per_page
        page_files = all_files[start_index:end_index]
        
        total_items = len(all_files)
        total_pages = max(1, (total_items + self.items_per_page - 1) // self.items_per_page)
        page_label.config(text=f"Page {current_page + 1} / {total_pages}")

        prev_btn.config(state="normal" if current_page > 0 else "disabled")
        next_btn.config(state="normal" if current_page < total_pages - 1 else "disabled")

        row_cursor = 0
        col_cursor = 0
        for filepath, is_duplicate_in_scan in page_files:
            thumb_frame = Frame(frame, bd=2, relief="flat") # Default relief
            if is_duplicate_in_scan:
                thumb_frame.config(relief="solid", bd=2, bg="red") # Highlight duplicates
            thumb_frame.grid(row=row_cursor, column=col_cursor, padx=5, pady=5)
            
            var = BooleanVar()
            var.set(filepath in self.selected_files)
            chk = Checkbutton(thumb_frame, variable=var, command=lambda f=filepath, v=var: self.toggle_selection(f, v))
            chk.pack(anchor="nw")

            try:
                if filepath.lower().endswith('.pdf'):
                    self.thumbnails[filepath] = self._create_pdf_thumbnail(filepath)
                else:
                    img = Image.open(filepath)
                    img.thumbnail(self.thumbnail_size)
                    self.thumbnails[filepath] = ImageTk.PhotoImage(img)
                
                if self.thumbnails[filepath]:
                    thumb_button = Button(thumb_frame, image=self.thumbnails[filepath], 
                                          command=lambda f=filepath: self.on_thumbnail_click(f))
                    thumb_button.pack()
                    # Bind drag events to the button and its parent frame
                    thumb_button.bind("<Button-1>", lambda e, f=filepath: self.on_drag_start(e, f))
                    thumb_button.bind("<B1-Motion>", self.on_drag_motion)
                    thumb_button.bind("<ButtonRelease-1>", self.on_drag_end)
                    thumb_frame.bind("<Button-1>", lambda e, f=filepath: self.on_drag_start(e, f))
                    thumb_frame.bind("<B1-Motion>", self.on_drag_motion)
                    thumb_frame.bind("<ButtonRelease-1>", self.on_drag_end)
                else:
                    raise ValueError("Thumbnail creation failed")

            except Exception:
                placeholder = Frame(thumb_frame, width=self.thumbnail_size[0], height=self.thumbnail_size[1], bg="grey")
                placeholder.pack()
                filename_label = Label(placeholder, text=os.path.basename(filepath), fg="white", bg="grey", wraplength=self.thumbnail_size[0]-10)
                filename_label.pack(expand=True, fill='both', padx=5)
                # Bind drag events to the placeholder frame as well
                placeholder.bind("<Button-1>", lambda e, f=filepath: self.on_drag_start(e, f))
                placeholder.bind("<B1-Motion>", self.on_drag_motion)
                placeholder.bind("<ButtonRelease-1>", self.on_drag_end)


            col_cursor += 1
            if col_cursor >= cols:
                col_cursor = 0
                row_cursor += 1
        
        if self.files_to_process:
            self.btn_start.config(state="normal")
        self.log("Thumbnail loading complete.")
        self.update_status("Ready.")

        # Bind drop events to the destination treeview
        self.dest_folder_tree.bind("<ButtonRelease-1>", self.on_drop)
        self.dest_folder_tree.bind("<Enter>", self.on_drop_enter)
        self.dest_folder_tree.bind("<Leave>", self.on_drop_leave)