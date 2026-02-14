"""
Screenshot Annotator for Claude Code
Hotkey: Ctrl+Shift+F12 -> Select region -> Annotate -> Clipboard + PNG
Runs silently in the background.
"""

import ctypes
import io
import math
import os
import sys
import threading
import tkinter as tk
from datetime import datetime
from tkinter import font as tkfont

import keyboard
import mss
import mss.tools
import win32clipboard
from PIL import Image, ImageDraw, ImageFont, ImageTk

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
HOTKEY = "ctrl+shift+f12"
SCREENSHOT_DIR = os.path.join(os.path.expanduser("~"), "Pictures", "Screenshots")
ANNOTATION_COLOR = "red"
ANNOTATION_WIDTH = 3
FONT_SIZE = 20
TEXT_PADDING = 4
MIN_SELECTION = 10  # minimum pixels for a valid selection

TOOL_RECTANGLE = "rectangle"
TOOL_ARROW = "arrow"
TOOL_TEXT = "text"

# Badge for numbered annotations
BADGE_RADIUS = 28  # Increased for better visibility
BADGE_COLOR = "#2563EB"  # Blue
BADGE_TEXT_COLOR = "#FFFFFF"


# ---------------------------------------------------------------------------
# DPI awareness (must be called before any window creation)
# ---------------------------------------------------------------------------
def set_dpi_awareness():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-monitor DPI aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Export helpers
# ---------------------------------------------------------------------------
def copy_image_to_clipboard(pil_image: Image.Image):
    """Copy a PIL Image to the Windows clipboard as CF_DIB."""
    output = io.BytesIO()
    pil_image.convert("RGB").save(output, "BMP")
    data = output.getvalue()
    # BMP file header is 14 bytes; CF_DIB expects data without it
    dib_data = data[14:]
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32clipboard.CF_DIB, dib_data)
    finally:
        win32clipboard.CloseClipboard()


def save_screenshot(pil_image: Image.Image) -> str:
    """Save the image as a timestamped PNG and return the path."""
    os.makedirs(SCREENSHOT_DIR, exist_ok=True)
    filename = f"screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    path = os.path.join(SCREENSHOT_DIR, filename)
    pil_image.save(path, "PNG")
    return path


# ---------------------------------------------------------------------------
# Font helper
# ---------------------------------------------------------------------------
def get_pil_font(size: int = FONT_SIZE) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in ("arial.ttf", "Arial.ttf", "segoeui.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


# ---------------------------------------------------------------------------
# RegionSelector – fullscreen overlay for area selection
# ---------------------------------------------------------------------------
class RegionSelector:
    """Fullscreen 'freeze-frame' overlay. User drags to select a rectangle."""

    def __init__(self, screenshot: Image.Image, callback, cancel_callback):
        self.screenshot = screenshot  # full physical-resolution image
        self.callback = callback
        self.cancel_callback = cancel_callback

        self.start_x = self.start_y = 0
        self.cur_x = self.cur_y = 0
        self.dragging = False

        # --- build overlay window ------------------------------------------------
        self.win = tk.Toplevel()
        self.win.attributes("-topmost", True)
        self.win.overrideredirect(True)

        # Cover entire virtual screen
        self.win.geometry(
            f"{self.win.winfo_screenwidth()}x{self.win.winfo_screenheight()}+0+0"
        )

        # Compute scale factor (physical pixels / logical tkinter pixels)
        screen_w_logical = self.win.winfo_screenwidth()
        self.scale_factor = self.screenshot.width / screen_w_logical

        # Resize screenshot to logical size for display
        display_w = screen_w_logical
        display_h = self.win.winfo_screenheight()
        self.display_image = self.screenshot.resize(
            (display_w, display_h), Image.LANCZOS
        )
        self.tk_image = ImageTk.PhotoImage(self.display_image)

        self.canvas = tk.Canvas(
            self.win, width=display_w, height=display_h,
            highlightthickness=0, cursor="crosshair"
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.canvas.create_image(0, 0, anchor=tk.NW, image=self.tk_image)

        # Overlay items (semi-transparent rectangles around selection)
        self._overlay_ids = []
        self._rect_id = None
        self._dim_id = None

        # Bindings
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.win.bind("<Escape>", self._on_escape)

        self.win.focus_force()
        self.win.grab_set()

    # --- drawing helpers ---
    def _draw_overlay(self):
        """Draw four stippled rectangles around the selection to dim the rest."""
        for oid in self._overlay_ids:
            self.canvas.delete(oid)
        self._overlay_ids.clear()

        x1, y1 = min(self.start_x, self.cur_x), min(self.start_y, self.cur_y)
        x2, y2 = max(self.start_x, self.cur_x), max(self.start_y, self.cur_y)
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()

        regions = [
            (0, 0, w, y1),       # top
            (0, y2, w, h),       # bottom
            (0, y1, x1, y2),     # left
            (x2, y1, w, y2),     # right
        ]
        for rx1, ry1, rx2, ry2 in regions:
            oid = self.canvas.create_rectangle(
                rx1, ry1, rx2, ry2,
                fill="black", stipple="gray50", outline=""
            )
            self._overlay_ids.append(oid)

    def _draw_selection_rect(self):
        if self._rect_id:
            self.canvas.delete(self._rect_id)
        x1, y1 = min(self.start_x, self.cur_x), min(self.start_y, self.cur_y)
        x2, y2 = max(self.start_x, self.cur_x), max(self.start_y, self.cur_y)
        self._rect_id = self.canvas.create_rectangle(
            x1, y1, x2, y2, outline="white", width=2, dash=(4, 4)
        )

    def _draw_dimensions(self):
        if self._dim_id:
            self.canvas.delete(self._dim_id)
        x1, y1 = min(self.start_x, self.cur_x), min(self.start_y, self.cur_y)
        x2, y2 = max(self.start_x, self.cur_x), max(self.start_y, self.cur_y)
        pw = int(abs(x2 - x1) * self.scale_factor)
        ph = int(abs(y2 - y1) * self.scale_factor)
        self._dim_id = self.canvas.create_text(
            x2 + 5, y2 + 5, anchor=tk.NW,
            text=f"{pw} x {ph}", fill="yellow",
            font=("Arial", 12, "bold")
        )

    # --- events ---
    def _on_press(self, event):
        self.start_x, self.start_y = event.x, event.y
        self.cur_x, self.cur_y = event.x, event.y
        self.dragging = True

    def _on_drag(self, event):
        if not self.dragging:
            return
        self.cur_x, self.cur_y = event.x, event.y
        self._draw_overlay()
        self._draw_selection_rect()
        self._draw_dimensions()

    def _on_release(self, event):
        if not self.dragging:
            return
        self.dragging = False
        self.cur_x, self.cur_y = event.x, event.y

        x1 = int(min(self.start_x, self.cur_x) * self.scale_factor)
        y1 = int(min(self.start_y, self.cur_y) * self.scale_factor)
        x2 = int(max(self.start_x, self.cur_x) * self.scale_factor)
        y2 = int(max(self.start_y, self.cur_y) * self.scale_factor)

        if abs(x2 - x1) < MIN_SELECTION or abs(y2 - y1) < MIN_SELECTION:
            self._on_escape(None)
            return

        # Clamp to image bounds
        x1 = max(0, x1)
        y1 = max(0, y1)
        x2 = min(self.screenshot.width, x2)
        y2 = min(self.screenshot.height, y2)

        cropped = self.screenshot.crop((x1, y1, x2, y2))
        self.win.grab_release()
        self.win.destroy()
        self.callback(cropped)

    def _on_escape(self, _event):
        self.win.grab_release()
        self.win.destroy()
        self.cancel_callback()


# ---------------------------------------------------------------------------
# AnnotationEditor – tkinter window with drawing tools
# ---------------------------------------------------------------------------
class AnnotationEditor:
    """Window for annotating a cropped screenshot."""

    def __init__(self, image: Image.Image, callback):
        self.original_image = image.copy()
        self.callback = callback  # called with final annotated PIL image

        self.current_tool = TOOL_RECTANGLE
        self.text_bg = "white"  # toggleable: "white" or "black"
        self.annotations = []   # list of annotation dicts
        self._canvas_items = [] # parallel list of canvas item id(s)
        self._annotation_counter = 0  # Global counter for numbered annotations
        self._drag_start = None
        self._drag_temp_id = None
        self._active_entry = None

        # --- window ---
        self.win = tk.Toplevel()
        self.win.title("Annotate Screenshot")
        self.win.attributes("-topmost", True)
        self.win.protocol("WM_DELETE_WINDOW", self._on_done)

        # Scale image if too large
        screen_w = self.win.winfo_screenwidth()
        screen_h = self.win.winfo_screenheight()
        max_w = int(screen_w * 0.8)
        max_h = int(screen_h * 0.8) - 60  # leave room for toolbar
        iw, ih = image.size
        self.display_scale = 1.0
        if iw > max_w or ih > max_h:
            self.display_scale = min(max_w / iw, max_h / ih)

        self.display_w = int(iw * self.display_scale)
        self.display_h = int(ih * self.display_scale)

        if self.display_scale != 1.0:
            self.display_image = image.resize(
                (self.display_w, self.display_h), Image.LANCZOS
            )
        else:
            self.display_image = image.copy()

        self.tk_image = ImageTk.PhotoImage(self.display_image)

        # --- toolbar ---
        toolbar = tk.Frame(self.win)
        toolbar.pack(side=tk.TOP, fill=tk.X, padx=5, pady=5)

        self._tool_buttons = {}
        for tool_name, label in [
            (TOOL_RECTANGLE, "Rectangle"),
            (TOOL_ARROW, "Arrow"),
            (TOOL_TEXT, "Text"),
        ]:
            btn = tk.Button(
                toolbar, text=label, width=10,
                command=lambda t=tool_name: self._select_tool(t)
            )
            btn.pack(side=tk.LEFT, padx=2)
            self._tool_buttons[tool_name] = btn

        self.bg_button = tk.Button(
            toolbar, text="Bg: White", width=10,
            command=self._toggle_text_bg
        )
        self.bg_button.pack(side=tk.LEFT, padx=2)

        tk.Button(toolbar, text="Undo", width=8, command=self._undo).pack(
            side=tk.LEFT, padx=2
        )
        tk.Button(toolbar, text="Done", width=8, command=self._on_done).pack(
            side=tk.RIGHT, padx=2
        )

        self._highlight_tool_button()

        # --- canvas ---
        self.canvas = tk.Canvas(
            self.win, width=self.display_w, height=self.display_h,
            highlightthickness=0, cursor="crosshair"
        )
        self.canvas.pack(padx=5, pady=(0, 5))
        self.canvas.create_image(0, 0, anchor=tk.NW, image=self.tk_image)

        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.win.bind("<Control-z>", lambda e: self._undo())
        self.win.bind("<Escape>", lambda e: self._cancel())
        self.win.bind("<Control-c>", lambda e: self._copy_to_clipboard())

        # Keyboard shortcuts for tools
        self.win.bind("1", lambda e: self._select_tool(TOOL_RECTANGLE))
        self.win.bind("2", lambda e: self._select_tool(TOOL_ARROW))
        self.win.bind("3", lambda e: self._select_tool(TOOL_TEXT))

        # Center window
        self.win.update_idletasks()
        ww = self.win.winfo_width()
        wh = self.win.winfo_height()
        x = (screen_w - ww) // 2
        y = (screen_h - wh) // 2
        self.win.geometry(f"+{x}+{y}")
        self.win.focus_force()

    # --- toolbar actions ---
    def _select_tool(self, tool):
        self._commit_text_entry()
        self.current_tool = tool
        self._highlight_tool_button()

    def _highlight_tool_button(self):
        for name, btn in self._tool_buttons.items():
            if name == self.current_tool:
                btn.config(relief=tk.SUNKEN, bg="#ccddff")
            else:
                btn.config(relief=tk.RAISED, bg="SystemButtonFace")

    def _toggle_text_bg(self):
        if self.text_bg == "white":
            self.text_bg = "black"
            self.bg_button.config(text="Bg: Black")
        else:
            self.text_bg = "white"
            self.bg_button.config(text="Bg: White")

    # --- number badge ---
    def _draw_number_badge(self, x, y, number):
        """Draw a numbered badge (blue circle with white number) on canvas."""
        r = int(BADGE_RADIUS * self.display_scale)

        # Blue circle
        circle_id = self.canvas.create_oval(
            x - r, y - r, x + r, y + r,
            fill=BADGE_COLOR, outline="#FFFFFF", width=2
        )

        # White number
        font_size = max(10, int(14 * self.display_scale))
        text_id = self.canvas.create_text(
            x, y, text=str(number),
            fill=BADGE_TEXT_COLOR,
            font=("Arial", font_size, "bold")
        )

        return [circle_id, text_id]

    # --- drawing events ---
    def _on_press(self, event):
        self._commit_text_entry()
        if self.current_tool in (TOOL_RECTANGLE, TOOL_ARROW):
            self._drag_start = (event.x, event.y)
        elif self.current_tool == TOOL_TEXT:
            self._place_text_entry(event.x, event.y)

    def _on_drag(self, event):
        if self._drag_start is None:
            return
        if self._drag_temp_id:
            self.canvas.delete(self._drag_temp_id)
            self._drag_temp_id = None

        sx, sy = self._drag_start
        if self.current_tool == TOOL_RECTANGLE:
            self._drag_temp_id = self.canvas.create_rectangle(
                sx, sy, event.x, event.y,
                outline=ANNOTATION_COLOR, width=ANNOTATION_WIDTH
            )
        elif self.current_tool == TOOL_ARROW:
            self._drag_temp_id = self.canvas.create_line(
                sx, sy, event.x, event.y,
                fill=ANNOTATION_COLOR, width=ANNOTATION_WIDTH, arrow=tk.LAST,
                arrowshape=(16, 20, 6)
            )

    def _on_release(self, event):
        if self._drag_start is None:
            return
        if self._drag_temp_id:
            self.canvas.delete(self._drag_temp_id)
            self._drag_temp_id = None

        sx, sy = self._drag_start
        ex, ey = event.x, event.y
        self._drag_start = None

        if abs(ex - sx) < 3 and abs(ey - sy) < 3:
            return  # too small, ignore

        if self.current_tool == TOOL_RECTANGLE:
            cid = self.canvas.create_rectangle(
                sx, sy, ex, ey,
                outline=ANNOTATION_COLOR, width=ANNOTATION_WIDTH
            )
            # Increment counter and add numbered badge
            self._annotation_counter += 1
            # Badge position: top-left corner, offset by badge radius
            x1, y1 = min(sx, ex), min(sy, ey)
            badge_offset = int(BADGE_RADIUS * self.display_scale)
            badge_x = x1 - badge_offset
            badge_y = y1 - badge_offset
            badge_ids = self._draw_number_badge(badge_x, badge_y, self._annotation_counter)

            self.annotations.append({
                "type": TOOL_RECTANGLE,
                "coords": (sx, sy, ex, ey),
                "number": self._annotation_counter,
                "badge_pos": (badge_x, badge_y),
            })
            self._canvas_items.append([cid] + badge_ids)

        elif self.current_tool == TOOL_ARROW:
            cid = self.canvas.create_line(
                sx, sy, ex, ey,
                fill=ANNOTATION_COLOR, width=ANNOTATION_WIDTH,
                arrow=tk.LAST, arrowshape=(16, 20, 6)
            )
            # Increment counter and add numbered badge
            self._annotation_counter += 1
            # Badge position: near the start point, offset
            badge_offset = int(BADGE_RADIUS * self.display_scale)
            badge_x = sx - badge_offset
            badge_y = sy - badge_offset
            badge_ids = self._draw_number_badge(badge_x, badge_y, self._annotation_counter)

            self.annotations.append({
                "type": TOOL_ARROW,
                "coords": (sx, sy, ex, ey),
                "number": self._annotation_counter,
                "badge_pos": (badge_x, badge_y),
            })
            self._canvas_items.append([cid] + badge_ids)

    # --- text tool ---
    def _place_text_entry(self, x, y):
        self._active_entry_pos = (x, y)
        self._active_entry = tk.Entry(
            self.canvas, font=("Arial", max(10, int(FONT_SIZE * self.display_scale))),
            fg=ANNOTATION_COLOR, bg="white", insertbackground=ANNOTATION_COLOR,
            bd=1, relief=tk.SOLID
        )
        self._active_entry.place(x=x, y=y)
        self._active_entry.focus_set()
        self._active_entry.bind("<Return>", self._confirm_text)
        self._active_entry.bind("<Escape>", lambda e: self._cancel_text())

    def _confirm_text(self, _event=None):
        if not self._active_entry:
            return
        text = self._active_entry.get().strip()
        x, y = self._active_entry_pos
        self._active_entry.destroy()
        self._active_entry = None
        if not text:
            return

        font_obj = tkfont.Font(family="Arial", size=max(10, int(FONT_SIZE * self.display_scale)), weight="bold")
        tw = font_obj.measure(text)
        th = font_obj.metrics("linespace")

        # Background rectangle
        bg_color = self.text_bg
        text_color = ANNOTATION_COLOR
        bg_id = self.canvas.create_rectangle(
            x - TEXT_PADDING, y - TEXT_PADDING,
            x + tw + TEXT_PADDING, y + th + TEXT_PADDING,
            fill=bg_color, outline=""
        )
        # Text
        txt_id = self.canvas.create_text(
            x, y, anchor=tk.NW, text=text,
            fill=text_color, font=font_obj
        )
        self.annotations.append({
            "type": TOOL_TEXT,
            "coords": (x, y),
            "text": text,
            "bg": bg_color,
        })
        self._canvas_items.append([bg_id, txt_id])

    def _commit_text_entry(self):
        if self._active_entry:
            self._confirm_text()

    def _cancel_text(self):
        if self._active_entry:
            self._active_entry.destroy()
            self._active_entry = None

    # --- undo ---
    def _undo(self):
        self._commit_text_entry()
        if not self.annotations:
            return
        removed = self.annotations.pop()
        ids = self._canvas_items.pop()
        for cid in ids:
            self.canvas.delete(cid)
        # Decrement counter if this was a numbered annotation
        if removed.get("number"):
            self._annotation_counter -= 1

    # --- done / cancel ---
    def _on_done(self):
        self._commit_text_entry()
        final = self._render_annotations()
        self.win.destroy()
        self.callback(final)

    def _cancel(self):
        self.win.destroy()

    def _copy_to_clipboard(self):
        """Copy current annotated image to clipboard without closing the editor."""
        self._commit_text_entry()
        final = self._render_annotations()
        copy_image_to_clipboard(final)
        # Brief visual feedback
        lbl = tk.Label(self.win, text=" Copied! ", bg="#22c55e", fg="white",
                       font=("Segoe UI", 11, "bold"))
        lbl.place(relx=0.5, rely=0, anchor=tk.N, y=5)
        self.win.after(1000, lbl.destroy)

    # --- render annotations onto PIL image ---
    def _render_annotations(self) -> Image.Image:
        img = self.original_image.copy()
        draw = ImageDraw.Draw(img)
        s = 1.0 / self.display_scale  # canvas coords -> image coords

        pil_font = get_pil_font(int(FONT_SIZE * s))
        badge_font = get_pil_font(int(14 * s))

        for ann in self.annotations:
            if ann["type"] == TOOL_RECTANGLE:
                x1, y1, x2, y2 = ann["coords"]
                rx0 = min(x1, x2) * s
                ry0 = min(y1, y2) * s
                rx1 = max(x1, x2) * s
                ry1 = max(y1, y2) * s
                draw.rectangle(
                    [rx0, ry0, rx1, ry1],
                    outline=ANNOTATION_COLOR,
                    width=max(1, int(ANNOTATION_WIDTH * s))
                )
                # Draw numbered badge
                if "number" in ann and ann["number"] > 0:
                    self._draw_badge_pil(draw, ann, s, badge_font)

            elif ann["type"] == TOOL_ARROW:
                x1, y1, x2, y2 = ann["coords"]
                lw = max(1, int(ANNOTATION_WIDTH * s))
                draw.line(
                    [x1 * s, y1 * s, x2 * s, y2 * s],
                    fill=ANNOTATION_COLOR, width=lw
                )
                # Arrowhead (triangle)
                self._draw_arrowhead(draw, x1 * s, y1 * s, x2 * s, y2 * s, lw)
                # Draw numbered badge
                if "number" in ann and ann["number"] > 0:
                    self._draw_badge_pil(draw, ann, s, badge_font)

            elif ann["type"] == TOOL_TEXT:
                tx, ty = ann["coords"]
                text = ann["text"]
                bg = ann["bg"]
                ix, iy = tx * s, ty * s
                bbox = pil_font.getbbox(text)
                tw = bbox[2] - bbox[0]
                th = bbox[3] - bbox[1]
                pad = int(TEXT_PADDING * s)
                draw.rectangle(
                    [ix - pad, iy - pad, ix + tw + pad, iy + th + pad],
                    fill=bg
                )
                draw.text((ix, iy), text, fill=ANNOTATION_COLOR, font=pil_font)

        return img

    def _draw_badge_pil(self, draw: ImageDraw.ImageDraw, ann: dict, scale: float, font):
        """Draw a numbered badge on the PIL image."""
        bx, by = ann["badge_pos"]
        bx, by = bx * scale, by * scale
        r = int(BADGE_RADIUS * scale)

        # Blue circle with white outline
        draw.ellipse([bx - r, by - r, bx + r, by + r], fill=BADGE_COLOR, outline="#FFFFFF", width=2)

        # White number centered
        text = str(ann["number"])
        bbox = font.getbbox(text)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text((bx - tw / 2, by - th / 2 - bbox[1]), text, fill=BADGE_TEXT_COLOR, font=font)

    @staticmethod
    def _draw_arrowhead(draw: ImageDraw.ImageDraw, x1, y1, x2, y2, line_width):
        """Draw a triangular arrowhead at (x2, y2)."""
        angle = math.atan2(y2 - y1, x2 - x1)
        arrow_len = max(14, line_width * 5)
        arrow_angle = math.radians(25)

        p1 = (x2, y2)
        p2 = (
            x2 - arrow_len * math.cos(angle - arrow_angle),
            y2 - arrow_len * math.sin(angle - arrow_angle),
        )
        p3 = (
            x2 - arrow_len * math.cos(angle + arrow_angle),
            y2 - arrow_len * math.sin(angle + arrow_angle),
        )
        draw.polygon([p1, p2, p3], fill=ANNOTATION_COLOR)


# ---------------------------------------------------------------------------
# ScreenshotApp – main controller
# ---------------------------------------------------------------------------
class ScreenshotApp:
    """Main application: hotkey listener + orchestration."""

    def __init__(self):
        self._busy = False

        self.root = tk.Tk()
        self.root.withdraw()  # hidden root window

        # Register global hotkey
        keyboard.add_hotkey(HOTKEY, self._on_hotkey, suppress=True)
        print(f"Screenshot Annotator running. Press {HOTKEY.upper()} to capture.")

        self.root.mainloop()

    # --- hotkey handler (called from keyboard thread) ---
    def _on_hotkey(self):
        # Schedule on the tkinter main thread
        self.root.after(0, self._start_capture)

    def _start_capture(self):
        if self._busy:
            return
        self._busy = True

        try:
            with mss.mss() as sct:
                # Capture primary monitor (or all monitors with sct.monitors[0])
                monitor = sct.monitors[0]  # full virtual screen
                sct_img = sct.grab(monitor)
                screenshot = Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX")

            RegionSelector(screenshot, self._on_region_selected, self._on_cancelled)
        except Exception as e:
            print(f"Capture error: {e}")
            self._busy = False

    def _on_region_selected(self, cropped_image: Image.Image):
        AnnotationEditor(cropped_image, self._on_annotation_done)

    def _on_annotation_done(self, final_image: Image.Image):
        try:
            copy_image_to_clipboard(final_image)
            path = save_screenshot(final_image)
            print(f"Saved: {path} (also copied to clipboard)")
        except Exception as e:
            print(f"Export error: {e}")
        finally:
            self._busy = False

    def _on_cancelled(self):
        self._busy = False


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    set_dpi_awareness()
    ScreenshotApp()
