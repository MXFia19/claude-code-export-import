"""Colours and ttk styles of the window: light and dark, on ttk's own 'clam'."""
import sys
import tkinter as tk
from tkinter import ttk, font as tkfont

LIGHT = dict(bg="#f7f8fa", side="#e9ecf0", field="#ffffff", text="#1b1f24", muted="#5a6470",
             line="#cfd5dc", hover="#dde2e8", accent="#0b6b73", accent_hover="#095860", on_accent="#ffffff",
             select="#cfe6e8")
DARK = dict(bg="#1c2025", side="#15181c", field="#262b32", text="#e6e9ec", muted="#9ba5b0",
            line="#39414a", hover="#2b3139", accent="#4dbac3", accent_hover="#6ccad2", on_accent="#0c1a1c",
            select="#23484d")


def system_is_dark():
    """Only Windows and macOS say so without a dependency; elsewhere, light."""
    try:
        if sys.platform == 'win32':
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as k:
                return winreg.QueryValueEx(k, 'AppsUseLightTheme')[0] == 0
        if sys.platform == 'darwin':
            import subprocess
            r = subprocess.run(['defaults', 'read', '-g', 'AppleInterfaceStyle'], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=3)
            return b'Dark' in r.stdout
    except Exception:
        pass
    return False


def sharp_text():
    """Without this Windows stretches the window on scaled displays, blurring it.
    Call before the first Tk()."""
    if sys.platform == 'win32':
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


def dark_title_bar(root, dark):
    if sys.platform == 'win32':
        try:
            import ctypes
            root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
            on = ctypes.c_int(int(dark))
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), ctypes.sizeof(on))
        except Exception:
            pass


def scale(widget):
    """Pixels per 96-dpi pixel, for the sizes Tk does not scale by itself."""
    return max(1.0, widget.winfo_fpixels('1i') / 96) if sys.platform == 'win32' else 1.0


def _box(root, n, c, on):
    """A checkbox n pixels wide, drawn point by point (no image files to ship)."""
    img = tk.PhotoImage(master=root, width=n, height=n)
    img.put(c['accent'] if on else c['muted'], to=(0, 0, n, n))
    if not on:
        img.put(c['field'], to=(1, 1, n - 1, n - 1))
        return img
    thick = max(2, round(n / 8))
    points = [(0.22, 0.50), (0.42, 0.70), (0.78, 0.28)]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        for i in range(2 * n + 1):
            x, y = (round((a + (b - a) * i / (2 * n)) * n) for a, b in ((x0, x1), (y0, y1)))
            img.put(c['on_accent'], to=(x, y - thick // 2, x + 1, y - thick // 2 + thick))
    return img


def apply(root, dark):
    """Style everything ttk under root; returns the palette, for the plain tk widgets."""
    c = DARK if dark else LIGHT
    px = scale(root)
    base = tkfont.Font(root=root, name='TkDefaultFont', exists=True)
    family = base.actual('family')
    size = 10 if sys.platform == 'win32' else abs(base.actual('size')) or 10
    fonts = root.__dict__.setdefault('_fonts', {})
    for name, delta, weight in (('body', 0, 'normal'), ('small', -1, 'normal'), ('strong', 0, 'bold'),
                                ('title', 6, 'bold')):
        if name not in fonts:
            fonts[name] = tkfont.Font(root=root, family=family, size=size + delta, weight=weight)

    def pad(*v):
        return tuple(int(x * px) for x in v)

    st = ttk.Style(root)
    st.theme_use('clam')
    st.configure('.', background=c['bg'], foreground=c['text'], fieldbackground=c['field'], font=fonts['body'],
                 bordercolor=c['line'], lightcolor=c['bg'], darkcolor=c['bg'], troughcolor=c['side'],
                 focuscolor=c['accent'], insertcolor=c['text'], selectbackground=c['accent'],
                 selectforeground=c['on_accent'])
    st.map('.', foreground=[('disabled', c['muted'])])

    st.configure('Side.TFrame', background=c['side'])
    st.configure('Title.TLabel', font=fonts['title'])
    st.configure('Strong.TLabel', font=fonts['strong'])
    st.configure('Muted.TLabel', foreground=c['muted'])
    st.configure('Small.TLabel', foreground=c['muted'], font=fonts['small'])
    st.configure('Empty.TLabel', foreground=c['muted'], background=c['field'])
    st.configure('Brand.TLabel', background=c['side'], font=fonts['strong'])

    st.configure('TButton', background=c['field'], bordercolor=c['line'], lightcolor=c['field'],
                 darkcolor=c['field'], padding=pad(12, 6), relief='flat')
    st.map('TButton', background=[('disabled', c['bg']), ('active', c['hover'])],
           lightcolor=[('active', c['hover'])], darkcolor=[('active', c['hover'])],
           bordercolor=[('focus', c['accent'])])
    st.configure('Accent.TButton', background=c['accent'], foreground=c['on_accent'], bordercolor=c['accent'],
                 lightcolor=c['accent'], darkcolor=c['accent'], font=fonts['strong'])
    st.map('Accent.TButton', background=[('disabled', c['hover']), ('active', c['accent_hover'])],
           foreground=[('disabled', c['muted'])],
           lightcolor=[('disabled', c['hover']), ('active', c['accent_hover'])],
           darkcolor=[('disabled', c['hover']), ('active', c['accent_hover'])],
           bordercolor=[('disabled', c['hover']), ('focus', c['text'])])
    # navigation: radio buttons without the dot, so the arrow keys and the
    # "selected" state come for free
    st.layout('Nav.TRadiobutton', [('Radiobutton.padding', {'sticky': 'nswe', 'children': [
        ('Radiobutton.focus', {'sticky': 'nswe', 'children': [('Radiobutton.label', {'sticky': 'w'})]})]})])
    st.configure('Nav.TRadiobutton', background=c['side'], padding=pad(14, 9))
    st.map('Nav.TRadiobutton', background=[('selected', c['bg']), ('active', c['hover'])],
           foreground=[('selected', c['accent'])], font=[('selected', fonts['strong'])])
    st.layout('Step.TRadiobutton', st.layout('Nav.TRadiobutton'))
    st.configure('Step.TRadiobutton', background=c['side'], padding=pad(14, 7))
    st.map('Step.TRadiobutton', background=[('selected', c['accent']), ('active', c['hover'])],
           foreground=[('selected', c['on_accent'])])

    for name in ('TCheckbutton', 'TRadiobutton'):
        st.configure(name, indicatorbackground=c['field'], indicatorforeground=c['on_accent'],
                     upperbordercolor=c['muted'], lowerbordercolor=c['muted'], indicatorsize=int(13 * px),
                     indicatormargin=pad(0, 0, 8, 0), padding=pad(0, 3))
        st.map(name, background=[('active', c['bg'])],
               indicatorbackground=[('selected', c['accent']), ('active', c['hover'])],
               foreground=[('disabled', c['muted'])])

    # clam marks a ticked box with a cross, which reads as "no": draw a tick instead
    images = root.__dict__.setdefault('_boxes', {})
    name = 'dark' if dark else 'light'
    if name not in images:
        images[name] = [_box(root, int(16 * px), c, on) for on in (False, True)]
        st.element_create(name + '.box', 'image', images[name][0], ('selected', images[name][1]), sticky='w',
                          width=int(24 * px))
    st.layout('TCheckbutton', [('Checkbutton.padding', {'sticky': 'nswe', 'children': [
        (name + '.box', {'side': 'left', 'sticky': ''}),
        ('Checkbutton.focus', {'side': 'left', 'sticky': 'w', 'children': [
            ('Checkbutton.label', {'sticky': 'nswe'})]})]})])

    st.configure('TEntry', padding=pad(8, 6), lightcolor=c['field'], darkcolor=c['field'])
    st.map('TEntry', bordercolor=[('focus', c['accent'])], lightcolor=[('focus', c['accent'])],
           fieldbackground=[('readonly', c['bg'])])

    st.configure('Treeview', background=c['field'], fieldbackground=c['field'], borderwidth=0, relief='flat',
                 # Tk's 20px rows clip any taller font, so follow the one in use
                 rowheight=fonts['body'].metrics('linespace') + int(12 * px))
    st.configure('Treeview', indicatorsize=int(9 * px), indicatormargins=pad(2, 0, 6, 0), arrowcolor=c['muted'],
                 foreground=c['text'])
    st.map('Treeview', background=[('selected', c['select'])], foreground=[('selected', c['text'])])
    st.configure('Treeview.Heading', background=c['bg'], foreground=c['muted'], font=fonts['small'],
                 relief='flat', padding=pad(6, 6), lightcolor=c['bg'], darkcolor=c['bg'], bordercolor=c['bg'])
    st.map('Treeview.Heading', background=[('active', c['hover'])])

    for o in ('Vertical', 'Horizontal'):
        name = o + '.TScrollbar'
        st.configure(name, background=c['line'], troughcolor=c['bg'], bordercolor=c['bg'], lightcolor=c['line'],
                     darkcolor=c['line'], arrowcolor=c['muted'], gripcount=0, arrowsize=int(12 * px))
        st.map(name, background=[('disabled', c['bg']), ('active', c['muted'])],
               lightcolor=[('disabled', c['bg'])], darkcolor=[('disabled', c['bg'])],
               arrowcolor=[('disabled', c['bg'])])
    st.configure('Horizontal.TProgressbar', background=c['accent'], troughcolor=c['side'], bordercolor=c['side'],
                 lightcolor=c['accent'], darkcolor=c['accent'], thickness=int(8 * px))
    root.configure(background=c['bg'])
    return c


def paint(widget, c, fonts):
    """The plain tk widgets (Text, Canvas) that ttk styles do not reach."""
    for w in widget.winfo_children():
        if isinstance(w, tk.Text):
            w.configure(background=c['field'], foreground=c['text'], insertbackground=c['text'], relief='flat',
                        selectbackground=c['accent'], selectforeground=c['on_accent'], highlightthickness=1,
                        highlightbackground=c['line'], highlightcolor=c['accent'], font=fonts['small'],
                        padx=8, pady=6)
        elif isinstance(w, tk.Canvas):
            w.configure(background=c['bg'], highlightthickness=0)
        paint(w, c, fonts)
