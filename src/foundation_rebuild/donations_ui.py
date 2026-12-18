# SPDX-License-Identifier: MPL-2.0
"""About & Support and its local payment image viewer."""
from dataclasses import dataclass
from pathlib import Path
from shutil import copyfile
import sys
import tkinter as tk
from tkinter import filedialog, ttk
from .help_content import ABOUT_SUPPORT
from .ui import existing_form, focus_window


@dataclass(frozen=True)
class PaymentMethod:
    label: str
    image: str = ''
    address: str = ''
    url: str = ''


# Use owner-approved assets and public addresses or URLs only.
PAYMENT_METHODS = (
    PaymentMethod('PayPal', 'PayPal.png'),
    PaymentMethod('Venmo', 'Venmo.png'),
    PaymentMethod('Zelle', 'Zelle.png'),
    PaymentMethod('Cardano (ADA)', 'Cardano.png'),
    PaymentMethod('Bitcoin (BTC)', 'Bitcoin.png'),
    PaymentMethod('Solana (SOL)', 'Solana.png'),
    PaymentMethod('Ko-fi'),
)


def image_directory():
    root = Path(sys._MEIPASS) if getattr(sys, 'frozen', False) else Path(__file__).parent
    return root / 'resources' / 'donations'


def open_about(app):
    about = existing_form(app, 'AboutWindow', lambda window: True)
    if about:
        gallery = existing_form(about, 'DonationsWindow', lambda window: True)
        return focus_window(gallery or about)
    return AboutWindow(app)


def center_on_owner(window, owner, width, height):
    x = max(0, owner.winfo_rootx() + (owner.winfo_width() - width) // 2)
    y = max(0, owner.winfo_rooty() + (owner.winfo_height() - height) // 2)
    window.geometry(f'{width}x{height}+{x}+{y}')


class AboutWindow(tk.Toplevel):
    def __init__(self, app):
        self.previous = app.grab_current()
        owner = self.previous.winfo_toplevel() if self.previous else app
        super().__init__(owner)
        self.return_focus = self.previous or app.about_button
        self.title('About & Support')
        center_on_owner(self, owner, 660, 610)
        self.minsize(440, 330)
        self.transient(owner)
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.bind('<Escape>', self.close)

        content = ttk.Frame(self, padding=(10, 10, 10, 0))
        content.pack(fill='both', expand=True)
        self.detail = tk.Text(content, wrap='word', padx=12, pady=8, font=('TkDefaultFont', 11))
        scroll = ttk.Scrollbar(content, command=self.detail.yview)
        self.detail.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.detail.pack(fill='both', expand=True)
        self.detail.tag_configure('heading', font=('TkDefaultFont', 13, 'bold'))
        headings = ('About TrustLedger', 'Our Philosophy — Pay It Forward', 'About the Creator')
        for paragraph in (headings[0] + '\n\n' + ABOUT_SUPPORT).split('\n\n'):
            self.detail.insert('end', paragraph, 'heading' if paragraph in headings else ())
            self.detail.insert('end', '\n\n')
        self.detail.configure(state='disabled')

        buttons = ttk.Frame(self, padding=10)
        buttons.pack(fill='x')
        self.donations_button = ttk.Button(buttons, text='Donations', command=self.open_donations)
        self.donations_button.pack(side='left')
        ttk.Button(buttons, text='Close', command=self.close).pack(side='right')
        self.grab_set()
        self.donations_button.focus_set()

    def open_donations(self):
        existing = existing_form(self, 'DonationsWindow', lambda window: True)
        return focus_window(existing) if existing else DonationsWindow(self)

    def close(self, event=None):
        self.destroy()
        if self.previous is not None and self.previous.winfo_exists():
            self.previous.grab_set()
        if self.return_focus.winfo_exists():
            self.return_focus.focus_set()
        return 'break'


class DonationsWindow(tk.Toplevel):
    def __init__(self, about_window):
        super().__init__(about_window)
        self.title('Donations')
        center_on_owner(self, about_window, 780, 730)
        self.minsize(490, 390)
        self.transient(about_window)
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.bind('<Escape>', self.close)
        self.image = self.source = self.photo = None

        sidebar = ttk.Frame(self, padding=(12, 12, 8, 12))
        sidebar.pack(side='left', fill='y')
        ttk.Label(sidebar, text='Payment methods').pack(anchor='w', pady=(0, 8))
        self.method_buttons = []
        self.selection = tk.StringVar(self)
        for method in PAYMENT_METHODS:
            source = image_directory() / method.image if method.image else None
            if source is not None and not source.is_file():
                source = None
            if source or method.address or method.url:
                button = ttk.Radiobutton(sidebar, text=method.label, value=method.label,
                                         variable=self.selection,
                                         command=lambda m=method, p=source: self.show_method(m, p))
                button.pack(fill='x', pady=3)
                self.method_buttons.append(button)
            elif method.label == 'Ko-fi':
                ttk.Label(sidebar, text='Ko-fi · Coming later').pack(anchor='w', pady=(14, 0))

        main = ttk.Frame(self, padding=12)
        main.pack(fill='both', expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(1, weight=1)
        self.heading = tk.StringVar(self, 'Donations are voluntary.')
        ttk.Label(main, textvariable=self.heading).grid(row=0, column=0, sticky='w', pady=(0, 6))
        self.canvas = tk.Canvas(main, background='white', highlightthickness=0)
        self.canvas.grid(row=1, column=0, sticky='nsew')
        horizontal = ttk.Scrollbar(main, orient='horizontal', command=self.canvas.xview)
        vertical = ttk.Scrollbar(main, command=self.canvas.yview)
        horizontal.grid(row=2, column=0, sticky='ew')
        vertical.grid(row=1, column=1, sticky='ns')
        self.canvas.configure(xscrollcommand=horizontal.set, yscrollcommand=vertical.set)
        self.image_item = self.canvas.create_image(0, 0, anchor='nw')
        self.canvas.bind('<Configure>', self.render)

        tools = ttk.Frame(main)
        tools.grid(row=3, column=0, sticky='ew', pady=(8, 0))
        self.zoom = ttk.Combobox(tools, state='readonly', values=('Fit', '100%', '150%', '200%'), width=6)
        self.zoom.current(0)
        self.zoom.bind('<<ComboboxSelected>>', self.render)
        self.zoom.pack(side='left')
        self.save_button = ttk.Button(tools, text='Save Image As', command=self.save_image, state='disabled')
        self.save_button.pack(side='left', padx=6)
        ttk.Button(tools, text='Close', command=self.close).pack(side='right')
        self.copy_tools = ttk.Frame(main)
        self.copy_tools.grid(row=4, column=0, sticky='w')
        self.status = tk.StringVar(self)
        ttk.Label(main, textvariable=self.status).grid(row=5, column=0, sticky='w')

        if self.method_buttons:
            self.method_buttons[0].invoke()
            self.method_buttons[0].focus_set()
        else:
            self.status.set('No payment methods are configured.')
        self.grab_set()

    def show_method(self, method, source):
        self.heading.set(method.label)
        self.status.set('')
        self.image = self.source = self.photo = None
        if source:
            try:
                from PIL import Image
                with Image.open(source) as original:
                    self.image = original.convert('RGBA')
                self.source = source
            except (ImportError, OSError):
                self.status.set('This payment image could not be opened.')
        self.save_button.configure(state='normal' if self.source else 'disabled')
        self.zoom.current(0)
        self.render()
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)
        for child in self.copy_tools.winfo_children():
            child.destroy()
        for label, value in (('Copy Address', method.address), ('Copy Link', method.url)):
            if value:
                ttk.Button(self.copy_tools, text=label,
                           command=lambda value=value: self.copy(value)).pack(side='left', pady=4)

    def render(self, event=None):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if self.image is None:
            self.canvas.itemconfigure(self.image_item, image='')
            self.canvas.configure(scrollregion=(0, 0, width, height))
            self.photo = None
            return
        from PIL import Image, ImageTk
        original_width, original_height = self.image.size
        choice = self.zoom.get()
        scale = (min(width / original_width, height / original_height)
                 if choice == 'Fit' else int(choice.rstrip('%')) / 100)
        size = (max(1, round(original_width * scale)), max(1, round(original_height * scale)))
        if self.photo is None or (self.photo.width(), self.photo.height()) != size:
            sampling = Image.Resampling.NEAREST if scale >= 1 else Image.Resampling.LANCZOS
            self.photo = ImageTk.PhotoImage(self.image.resize(size, sampling), master=self)
            self.canvas.itemconfigure(self.image_item, image=self.photo)
        extent = (max(width, size[0]), max(height, size[1]))
        self.canvas.coords(self.image_item, (extent[0] - size[0]) // 2, (extent[1] - size[1]) // 2)
        self.canvas.configure(scrollregion=(0, 0, *extent))

    def save_image(self):
        if self.source is None:
            return
        source = self.source
        target = filedialog.asksaveasfilename(parent=self, title='Save Image As',
                                              initialfile=source.name, defaultextension=source.suffix)
        if target:
            try:
                copyfile(source, target)
                self.status.set('Original image saved.')
            except OSError:
                self.status.set('Could not save the image to that location.')

    def copy(self, value):
        self.clipboard_clear()
        self.clipboard_append(value)
        self.status.set('Copied to clipboard.')

    def close(self, event=None):
        parent = self.master
        self.destroy()
        if parent.winfo_exists():
            parent.grab_set()
            parent.donations_button.focus_set()
        return 'break'
