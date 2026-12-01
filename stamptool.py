#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Stamptool (서증번호 자동입력기)
법률가 및 법률 실무자를 위한 PDF 서증번호 자동 입력 프로그램.

파일명 규칙에 따라 PDF 우하단에 '갑 제1호증', '소명 제1호증', '참고자료 1' 등을
자동으로 입력합니다. 변호사·변리사·노무사·법무사 및 법률사무원을 위해 만들었습니다.

An exhibit-stamping tool for legal professionals.
Adds Korean court exhibit labels to PDFs based on file names.

실행:  python stamptool.py            (창이 뜹니다)
설치:  pip install pypdf reportlab
       pip install pypdfium2 pillow tkinterdnd2   (미리보기·끌어다놓기용, 없어도 동작합니다)

저장소:  https://github.com/Eunique-chokoh/stamptool
라이선스: MIT
"""

import io
import math
import os
import random
import queue
import re
import sys
import threading
from pathlib import Path

from pypdf import PdfReader, PdfWriter, Transformation
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

APP_NAME = "Stamptool"
APP_SUBTITLE = "서증번호 자동입력기"

# ─────────────────────────────────────────────────────────────
#  ↓ 배포하시는 분이 이 세 줄만 고치면 창 제목과 하단 표시가 바뀝니다
# ─────────────────────────────────────────────────────────────
APP_VERSION = "1.1.0"
CREDIT = "by Eunique × Claude"
REPO_URL = "https://github.com/Eunique-chokoh/stamptool"

# ─────────────────────────────────────────────────────────────
#  색상
# ─────────────────────────────────────────────────────────────
RED = (0.85, 0.11, 0.13)
BLUE = (0.10, 0.30, 0.80)
BLACK = (0.0, 0.0, 0.0)

# ─────────────────────────────────────────────────────────────
#  파일명 규칙   {n}=번호, {b}=가지번호
#  color 를 바꾸면 해당 접두사의 도장 색이 바뀝니다
# ─────────────────────────────────────────────────────────────
RULES = {
    "갑":   {"main": "갑 제{n}호증",    "branch": "갑 제{n}호증의 {b}",    "color": RED},
    "을":   {"main": "을 제{n}호증",    "branch": "을 제{n}호증의 {b}",    "color": BLUE},
    "병":   {"main": "병 제{n}호증",    "branch": "병 제{n}호증의 {b}",    "color": RED},
    "정":   {"main": "정 제{n}호증",    "branch": "정 제{n}호증의 {b}",    "color": RED},
    "소갑": {"main": "소갑 제{n}호증",  "branch": "소갑 제{n}호증의 {b}",  "color": RED},
    "소을": {"main": "소을 제{n}호증",  "branch": "소을 제{n}호증의 {b}",  "color": BLUE},
    "소":   {"main": "소명 제{n}호증",  "branch": "소명 제{n}호증의 {b}",  "color": RED},
    "소명": {"main": "소명 제{n}호증",  "branch": "소명 제{n}호증의 {b}",  "color": RED},
    "소명자료": {"main": "소명자료 {n}", "branch": "소명자료 {n}의 {b}", "color": RED},
    "참":       {"main": "참고자료 {n}", "branch": "참고자료 {n}의 {b}", "color": RED},
    "참고":     {"main": "참고자료 {n}", "branch": "참고자료 {n}의 {b}", "color": RED},
    "참고자료": {"main": "참고자료 {n}", "branch": "참고자료 {n}의 {b}", "color": RED},
    "첨":       {"main": "첨부자료 {n}", "branch": "첨부자료 {n}의 {b}", "color": RED},
    "첨부":     {"main": "첨부자료 {n}", "branch": "첨부자료 {n}의 {b}", "color": RED},
    "첨부자료": {"main": "첨부자료 {n}", "branch": "첨부자료 {n}의 {b}", "color": RED},
}


def _build_name_re(rules):
    """접두사 목록에서 파일명 정규식을 만듭니다. 긴 접두사부터 맞춰야
    '소명'이 '소'로 잘리지 않습니다."""
    alt = "|".join(re.escape(k) for k in sorted(rules, key=len, reverse=True))
    return re.compile(
        r"^(?P<prefix>" + alt + r")"          # 갑 / 소명 / 첨부 …
        r"[\s_\-]*(?:제)?[\s_\-]*(?:호증)?[\s_\-]*(?:제)?[\s_\-]*"
        r"(?P<num>\d+)"                        # 번호
        r"(?:\s*-\s*(?P<branch1>\d+))?"       # 가지번호 (갑3-2)
        r"(?:\s*호증)?"                        # 번호 뒤에는 '호증'만 붙일 수 있음
        r"(?:\s*의\s*(?P<branch2>\d+))?"      # 가지번호 (갑 제3호증의 2)
        r"(?:[_\s](?P<desc>.*))?$"             # 설명은 반드시 _ 나 공백으로 띄움
    )


NAME_RE = _build_name_re(RULES)

STYLES = {
    "네모 테두리": "box",
    "손글씨 도장": "handdrawn",
    "글자만": "plain",
}

COLOR_CHOICES = {
    "접두사별 자동": None,
    "빨강": RED,
    "파랑": BLUE,
    "검정": BLACK,
}


# ─────────────────────────────────────────────────────────────
#  폰트
# ─────────────────────────────────────────────────────────────
def register_font(ttf_path=None, gothic=False):
    """한글 폰트 등록. TTF 경로를 주면 그것을, 아니면 PDF 내장 한국어 폰트를 씁니다."""
    if ttf_path:
        name = "UserKorean"
        try:
            pdfmetrics.registerFont(TTFont(name, ttf_path))
            return name
        except Exception:
            pass
    cid = "HYGothic-Medium" if gothic else "HYSMyeongJo-Medium"
    try:
        pdfmetrics.getFont(cid)
        return cid
    except Exception:
        pass
    try:
        pdfmetrics.registerFont(UnicodeCIDFont(cid))
        return cid
    except Exception:
        pass
    # 내장 한국어 폰트를 못 쓰면 시스템 글꼴로 대체
    candidates = [
        r"C:\Windows\Fonts\malgun.ttf",
        r"C:\Windows\Fonts\batang.ttc",
        r"C:\Windows\Fonts\gulim.ttc",
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        "/Library/Fonts/AppleGothic.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont("SysKorean", path))
                return "SysKorean"
            except Exception:
                continue
    raise RuntimeError(
        "한글 글꼴을 찾지 못했습니다. 화면에서 '글꼴 파일'에 TTF를 직접 지정해 주세요."
    )


# ─────────────────────────────────────────────────────────────
#  파일명 → 표시 문구
# ─────────────────────────────────────────────────────────────
def parse_parts(stem, rules=RULES):
    """파일명을 접두사·번호·가지번호·설명으로 나눕니다. 규칙에 안 맞으면 None."""
    m = NAME_RE.match(stem.strip())
    if not m:
        return None
    prefix = m.group("prefix")
    if prefix not in rules:
        return None
    return {
        "prefix": prefix,
        "num": int(m.group("num")),
        "branch": int(m.group("branch1") or m.group("branch2"))
                  if (m.group("branch1") or m.group("branch2")) else None,
        "desc": (m.group("desc") or "").strip(),
    }


def parse_name(stem, rules=RULES):
    """파일명 → 찍을 문구.  '갑3-2_판결문' → '갑 제3호증의 2'"""
    p = parse_parts(stem, rules)
    if not p:
        return None
    r = rules[p["prefix"]]
    if p["branch"] is not None:
        return r["branch"].format(n=p["num"], b=p["branch"])
    return r["main"].format(n=p["num"])


def label_color(stem, label="", rules=RULES):
    """접두사에 따른 도장 색. 규칙에 안 맞으면 직접 입력한 문구로 판단합니다."""
    p = parse_parts(stem, rules)
    if p:
        return rules[p["prefix"]].get("color", RED)
    for k in sorted(rules, key=len, reverse=True):
        if label.startswith(k):
            return rules[k].get("color", RED)
    return RED


def output_name(stem, marker="stmp", digits=2, rules=RULES):
    """저장할 파일명(확장자 제외)을 만듭니다.

        갑1                  → 갑_01_stmp
        갑제1호증             → 갑_01_stmp
        갑3-2_96후1598판결문   → 갑_03-2_stmp_96후1598판결문
        메모 (규칙 밖)         → stmp_메모
    """
    s = stem.strip()
    p = parse_parts(s, rules)
    if not p:
        return f"{marker}_{s}" if marker else s

    num = str(p["num"]).zfill(max(1, int(digits)))
    core = f"{p['prefix']}_{num}"
    if p["branch"] is not None:
        core += f"-{p['branch']}"

    tail = [core]
    if marker:
        tail.append(marker)
    if p["desc"]:
        tail.append(p["desc"])
    return "_".join(tail)


# ─────────────────────────────────────────────────────────────
#  도장 그리기
# ─────────────────────────────────────────────────────────────
def _rough_line(c, x1, y1, x2, y2, rnd, amp, overshoot):
    """손으로 그은 듯 살짝 흔들리고 끝이 튀어나오는 선."""
    dx, dy = x2 - x1, y2 - y1
    ln = math.hypot(dx, dy) or 1.0
    ux, uy = dx / ln, dy / ln
    px, py = -uy, ux  # 수직 방향

    s = rnd.uniform(0.3, 1.0) * overshoot
    e = rnd.uniform(0.3, 1.0) * overshoot
    x1, y1 = x1 - ux * s, y1 - uy * s
    x2, y2 = x2 + ux * e, y2 + uy * e

    p = c.beginPath()
    p.moveTo(x1, y1)
    steps = 4
    for i in range(1, steps + 1):
        t = i / steps
        j = 0 if i == steps else rnd.uniform(-amp, amp)
        p.lineTo(x1 + (x2 - x1) * t + px * j, y1 + (y2 - y1) * t + py * j)
    c.drawPath(p, stroke=1, fill=0)


def draw_stamp(c, label, page_w, page_h, *, style="box", color=RED, font="Helvetica",
               size=22, margin_x=45, margin_y=45, white_bg=False, bg_alpha=1.0,
               seed=None):
    """캔버스 c의 우하단에 label을 그립니다. (page_w/h = 보이는 페이지 크기)"""
    rnd = random.Random(seed if seed is not None else label)

    c.setFont(font, size)
    tw = pdfmetrics.stringWidth(label, font, size)
    pad_x, pad_y = size * 0.55, size * 0.42

    box_w = tw + pad_x * 2
    box_h = size + pad_y * 2
    bx = page_w - margin_x - box_w
    by = margin_y
    tx = bx + pad_x
    ty = by + pad_y + size * 0.22          # 시각적 중심 보정

    if white_bg:
        c.saveState()
        try:
            # 0 = 아예 안 가림, 1 = 완전히 가림
            c.setFillAlpha(max(0.0, min(1.0, float(bg_alpha))))
        except Exception:
            pass                      # 구버전 reportlab 이면 불투명하게 처리
        c.setFillColorRGB(1, 1, 1)
        c.rect(bx, by, box_w, box_h, stroke=0, fill=1)
        c.restoreState()
        try:
            c.setFillAlpha(1.0)
        except Exception:
            pass

    if style == "handdrawn":
        c.saveState()
        c.setStrokeColorRGB(*color)
        c.setLineWidth(max(2.2, size * 0.14))
        c.setLineCap(1)
        c.setLineJoin(1)
        amp = size * 0.055
        ov = size * 0.30
        corners = [(bx, by), (bx + box_w, by), (bx + box_w, by + box_h), (bx, by + box_h)]
        for i in range(4):
            x1, y1 = corners[i]
            x2, y2 = corners[(i + 1) % 4]
            _rough_line(c, x1, y1, x2, y2, rnd, amp, ov)
        c.restoreState()
    elif style == "box":
        c.saveState()
        c.setStrokeColorRGB(*color)
        c.setLineWidth(max(1.2, size * 0.09))
        c.setLineJoin(0)
        c.rect(bx, by, box_w, box_h, stroke=1, fill=0)
        c.restoreState()

    c.setFillColorRGB(*color)
    c.drawString(tx, ty, label)


# ─────────────────────────────────────────────────────────────
#  PDF 처리
# ─────────────────────────────────────────────────────────────
def _overlay_page(label, w, h, opts):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(w, h))
    draw_stamp(c, label, w, h, **opts)
    c.showPage()
    c.save()
    buf.seek(0)
    return PdfReader(buf).pages[0]


def _open_reader(src):
    reader = PdfReader(str(src))
    if reader.is_encrypted:
        if reader.decrypt("") == 0:
            raise RuntimeError("암호가 걸린 PDF")
    return reader


def _build_stamped_writer(reader, label, opts, all_pages=False):
    """표시를 찍은 PdfWriter 를 돌려줍니다.

    pypdf 7 부터는 writer 에 붙지 않은 page 에 합성할 수 없으므로
    (merge_transformed_page → replace_contents 제거), 먼저 writer 로 복제한 뒤
    writer.pages 위에서 합성합니다. pypdf 6 에서도 같은 방식이 동작합니다.
    """
    writer = PdfWriter(clone_from=reader)
    for i, page in enumerate(writer.pages):
        if not (all_pages or i == 0):
            continue
        box = page.cropbox
        w, h = float(box.width), float(box.height)
        x0, y0 = float(box.left), float(box.bottom)
        rot = int(page.get("/Rotate", 0) or 0) % 360
        vw, vh = (h, w) if rot in (90, 270) else (w, h)

        overlay = _overlay_page(label, vw, vh, opts)
        shift = {0: (0, 0), 90: (w, 0), 180: (w, h), 270: (0, h)}[rot]
        ctm = Transformation().rotate(rot).translate(shift[0] + x0, shift[1] + y0)
        page.merge_transformed_page(overlay, ctm)
    return writer


def stamp_pdf(src, dst, label, *, all_pages=False, **opts):
    reader = _open_reader(src)
    writer = _build_stamped_writer(reader, label, opts, all_pages)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "wb") as f:
        writer.write(f)
    return len(writer.pages)


# ─────────────────────────────────────────────────────────────
#  미리보기 (pypdfium2 + Pillow 가 있을 때만)
# ─────────────────────────────────────────────────────────────
def render_preview(pdf_path, label, opts, all_pages=False, max_px=520):
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return None
    reader = _open_reader(pdf_path)
    writer = _build_stamped_writer(reader, label, opts, all_pages=False)

    page = writer.pages[0]
    box = page.cropbox
    w, h = float(box.width), float(box.height)
    rot = int(page.get("/Rotate", 0) or 0) % 360
    vw, vh = (h, w) if rot in (90, 270) else (w, h)

    tmp = io.BytesIO()
    writer.write(tmp)
    tmp.seek(0)
    doc = pdfium.PdfDocument(tmp)
    try:
        scale = max_px / max(vw, vh)
        img = doc[0].render(scale=scale).to_pil().convert("RGB")
    finally:
        try:
            doc.close()
        except Exception:
            pass
    return img


# ─────────────────────────────────────────────────────────────
#  GUI
# ─────────────────────────────────────────────────────────────
def run_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk

    # 드래그 앤 드롭 지원 (tkinterdnd2 가 설치돼 있을 때만)
    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD
        root = TkinterDnD.Tk()
        dnd_ok = True
    except Exception:
        root = tk.Tk()
        dnd_ok = False

    root.title(f"{APP_NAME} ({APP_SUBTITLE})  v{APP_VERSION}   —   {CREDIT}")
    root.geometry("1060x760")
    root.minsize(980, 630)

    items = []          # [{'path': Path, 'label': str, 'manual': bool}]
    preview_img_ref = {}

    # ── 상태 변수
    v_style = tk.StringVar(value="네모 테두리")
    v_color = tk.StringVar(value="접두사별 자동")
    v_size = tk.IntVar(value=22)
    v_mx = tk.IntVar(value=45)
    v_my = tk.IntVar(value=45)
    v_all = tk.BooleanVar(value=False)
    v_bg = tk.BooleanVar(value=False)
    v_bgopacity = tk.IntVar(value=65)
    v_gothic = tk.BooleanVar(value=False)
    v_font = tk.StringVar(value="")
    v_out = tk.StringVar(value="")
    v_mark = tk.BooleanVar(value=True)
    v_marktext = tk.StringVar(value="stmp")
    v_digits = tk.IntVar(value=2)
    v_status = tk.StringVar(value="PDF를 추가하세요.")

    # ── 레이아웃
    # 창 맨 아래 표시줄 (좌우 패널보다 먼저 자리를 잡아야 항상 보입니다)
    footer = ttk.Frame(root)
    footer.pack(side="bottom", fill="x")
    ttk.Separator(footer, orient="horizontal").pack(fill="x")
    ttk.Label(footer, text=f"{APP_NAME} ({APP_SUBTITLE})  v{APP_VERSION}   ·   {CREDIT}",
              foreground="#888", font=("", 9)).pack(side="right", padx=12, pady=3)
    ttk.Label(footer, text=REPO_URL, foreground="#888", font=("", 9)).pack(
        side="left", padx=12, pady=3)

    left = ttk.Frame(root, padding=10)
    left.pack(side="left", fill="both", expand=True)
    right = ttk.Frame(root, padding=10)
    right.pack(side="right", fill="y")

    ttk.Label(left, text="1. 파일 추가", font=("", 11, "bold")).pack(anchor="w")
    btns = ttk.Frame(left)
    btns.pack(fill="x", pady=4)

    cols = ("file", "label", "out")
    tree = ttk.Treeview(left, columns=cols, show="headings", height=8)
    tree.heading("file", text="원본 파일명")
    tree.heading("label", text="찍힐 문구  (더블클릭 수정)")
    tree.heading("out", text="저장될 파일명")
    tree.column("file", width=200)
    tree.column("label", width=170)
    tree.column("out", width=200)

    # 아래쪽 설정·실행 영역은 창이 작아도 항상 보이도록 먼저 자리를 잡아둡니다
    bottom = ttk.Frame(left)
    bottom.pack(side="bottom", fill="x")
    tree.pack(fill="both", expand=True, pady=(4, 8))

    def out_name_for(p):
        mark = (v_marktext.get().strip() if v_mark.get() else "")
        return output_name(p.stem, mark, int(v_digits.get() or 2)) + p.suffix

    def color_for(it):
        chosen = COLOR_CHOICES[v_color.get()]
        return chosen if chosen else label_color(it["path"].stem, it["label"])

    def refresh_tree():
        tree.delete(*tree.get_children())
        for i, it in enumerate(items):
            lbl = it["label"] or "⚠ 규칙에 안 맞음 — 더블클릭해서 입력"
            tree.insert("", "end", iid=str(i),
                        values=(it["path"].name, lbl, out_name_for(it["path"])))
        n_ok = sum(1 for it in items if it["label"])
        v_status.set(f"{len(items)}개 중 {n_ok}개 준비됨")

    def add_paths(paths):
        exist = {it["path"] for it in items}
        expanded = []
        for p in paths:
            p = Path(str(p).strip())
            if p.is_dir():
                expanded.extend(sorted(p.glob("*.pdf")))
            else:
                expanded.append(p)
        for p in expanded:
            if p.suffix.lower() != ".pdf" or p in exist or not p.exists():
                continue
            exist.add(p)
            items.append({"path": p, "label": parse_name(p.stem) or "", "manual": False})
        items.sort(key=lambda it: it["path"].name)
        if items and not v_out.get():
            v_out.set(str(items[0]["path"].parent / "번호입력완료"))
        refresh_tree()
        update_preview()

    def add_files():
        fs = filedialog.askopenfilenames(title="PDF 선택", filetypes=[("PDF", "*.pdf")])
        add_paths(fs)

    def add_folder():
        d = filedialog.askdirectory(title="폴더 선택")
        if d:
            add_paths(sorted(Path(d).glob("*.pdf")))

    # ── 드래그 앤 드롭
    def on_drop(event):
        # 경로에 공백이 있으면 {…} 로 묶여 오므로 Tcl 리스트로 분해
        try:
            paths = root.tk.splitlist(event.data)
        except Exception:
            paths = [event.data]
        add_paths(paths)
        return event.action if hasattr(event, "action") else None

    if dnd_ok:
        for w in (tree, left):
            try:
                w.drop_target_register(DND_FILES)
                w.dnd_bind("<<Drop>>", on_drop)
            except Exception:
                pass
        dnd_msg = "PDF 파일이나 폴더를 이 목록 위로 끌어다 놓아도 됩니다."
    else:
        dnd_msg = ("끌어다 놓기를 쓰려면 명령창에서:  pip install tkinterdnd2  "
                   "(설치 후 프로그램을 다시 실행하세요)")
    ttk.Label(left, text=dnd_msg, foreground="#0a6", font=("", 9)).pack(
        anchor="w", before=tree)

    def remove_sel():
        for iid in sorted(tree.selection(), key=int, reverse=True):
            items.pop(int(iid))
        refresh_tree()
        update_preview()

    def clear_all():
        items.clear()
        refresh_tree()
        update_preview()

    def edit_label(event=None):
        sel = tree.selection()
        if not sel:
            return
        i = int(sel[0])
        cur = items[i]["label"]
        new = simpledialog.askstring("문구 수정", f"{items[i]['path'].name}\n\n찍을 문구:",
                                     initialvalue=cur, parent=root)
        if new is not None:
            items[i]["label"] = new.strip()
            items[i]["manual"] = True
            refresh_tree()
            update_preview()

    tree.bind("<Double-1>", edit_label)
    tree.bind("<<TreeviewSelect>>", lambda e: update_preview())

    ttk.Button(btns, text="PDF 파일 추가", command=add_files).pack(side="left")
    ttk.Button(btns, text="폴더 통째로 추가", command=add_folder).pack(side="left", padx=4)
    ttk.Button(btns, text="선택 삭제", command=remove_sel).pack(side="left")
    ttk.Button(btns, text="비우기", command=clear_all).pack(side="left", padx=4)

    # ── 옵션
    ttk.Label(bottom, text="2. 모양 설정", font=("", 11, "bold")).pack(anchor="w", pady=(6, 0))
    opt = ttk.Frame(bottom)
    opt.pack(fill="x", pady=4)

    ttk.Label(opt, text="스타일").grid(row=0, column=0, sticky="w")
    cb = ttk.Combobox(opt, textvariable=v_style, values=list(STYLES), state="readonly", width=12)
    cb.grid(row=0, column=1, sticky="w", padx=(4, 14))
    cb.bind("<<ComboboxSelected>>", lambda e: update_preview())

    ttk.Label(opt, text="색상").grid(row=0, column=4, sticky="w")
    cbc = ttk.Combobox(opt, textvariable=v_color, values=list(COLOR_CHOICES),
                       state="readonly", width=12)
    cbc.grid(row=0, column=5, sticky="w", padx=(4, 14))
    cbc.bind("<<ComboboxSelected>>", lambda e: update_preview())

    def spin(parent, label, var, frm, to, r, ccol):
        ttk.Label(parent, text=label).grid(row=r, column=ccol, sticky="w")
        s = ttk.Spinbox(parent, from_=frm, to=to, textvariable=var, width=6,
                        command=lambda: update_preview())
        s.grid(row=r, column=ccol + 1, sticky="w", padx=(4, 14))
        s.bind("<KeyRelease>", lambda e: update_preview())

    spin(opt, "글자 크기", v_size, 8, 60, 0, 2)
    spin(opt, "오른쪽 여백", v_mx, 0, 300, 1, 0)
    spin(opt, "아래 여백", v_my, 0, 300, 1, 2)

    chk = ttk.Frame(bottom)
    chk.pack(fill="x")
    ttk.Checkbutton(chk, text="모든 쪽에 찍기", variable=v_all).pack(side="left")
    ttk.Checkbutton(chk, text="흰 바탕 깔기", variable=v_bg,
                    command=lambda: update_preview()).pack(side="left", padx=(10, 2))
    s_bg = ttk.Spinbox(chk, from_=0, to=100, increment=5, textvariable=v_bgopacity,
                       width=5, command=lambda: update_preview())
    s_bg.pack(side="left")
    s_bg.bind("<KeyRelease>", lambda e: update_preview())
    ttk.Label(chk, text="% 진하기 (100=완전히 가림)", foreground="#666").pack(side="left", padx=(2, 10))
    ttk.Checkbutton(chk, text="고딕체", variable=v_gothic,
                    command=lambda: update_preview()).pack(side="left")

    fontrow = ttk.Frame(bottom)
    fontrow.pack(fill="x", pady=4)
    ttk.Label(fontrow, text="글꼴 파일(선택)").pack(side="left")
    ttk.Entry(fontrow, textvariable=v_font).pack(side="left", fill="x", expand=True, padx=4)

    def pick_font():
        f = filedialog.askopenfilename(title="TTF 글꼴 선택",
                                       filetypes=[("글꼴", "*.ttf *.otf")])
        if f:
            v_font.set(f)
            update_preview()
    ttk.Button(fontrow, text="찾기", command=pick_font, width=6).pack(side="left")

    # ── 저장 위치 + 실행
    ttk.Label(bottom, text="3. 저장 위치", font=("", 11, "bold")).pack(anchor="w", pady=(6, 0))
    outrow = ttk.Frame(bottom)
    outrow.pack(fill="x", pady=4)
    ttk.Entry(outrow, textvariable=v_out).pack(side="left", fill="x", expand=True)

    def pick_out():
        d = filedialog.askdirectory(title="저장 폴더")
        if d:
            v_out.set(d)
    ttk.Button(outrow, text="찾기", command=pick_out, width=6).pack(side="left", padx=4)

    markrow = ttk.Frame(bottom)
    markrow.pack(fill="x", pady=(2, 0))
    ttk.Checkbutton(markrow, text="파일명에 표시 붙이기", variable=v_mark,
                    command=lambda: refresh_tree()).pack(side="left")
    e_mark = ttk.Entry(markrow, textvariable=v_marktext, width=10)
    e_mark.pack(side="left", padx=6)
    e_mark.bind("<KeyRelease>", lambda e: refresh_tree())
    ttk.Label(markrow, text="   번호 자릿수").pack(side="left")
    s_dig = ttk.Spinbox(markrow, from_=1, to=4, textvariable=v_digits, width=4,
                        command=lambda: refresh_tree())
    s_dig.pack(side="left", padx=4)
    s_dig.bind("<KeyRelease>", lambda e: refresh_tree())
    ttk.Label(markrow, text="예) 갑3-2_판결문.pdf → 갑_03-2_stmp_판결문.pdf",
              foreground="#666").pack(side="left", padx=(8, 0))

    runrow = ttk.Frame(bottom)
    runrow.pack(fill="x", pady=(6, 0))
    run_btn = ttk.Button(runrow, text="번호 입력 실행")
    run_btn.pack(side="left")
    ttk.Label(runrow, textvariable=v_status).pack(side="left", padx=10)

    # ── 미리보기 패널
    ttk.Label(right, text="미리보기", font=("", 11, "bold")).pack(anchor="w")
    canv = tk.Label(right, background="#e9e9e9", width=64, height=34)
    canv.pack(pady=6)
    ttk.Label(right, text="목록에서 파일을 고르면\n결과가 여기 보입니다.",
              foreground="#666", justify="center").pack()

    def current_opts():
        return dict(
            style=STYLES[v_style.get()],
            font=register_font(v_font.get() or None, v_gothic.get()),
            size=int(v_size.get() or 22),
            margin_x=int(v_mx.get() or 0),
            margin_y=int(v_my.get() or 0),
            white_bg=v_bg.get(),
            bg_alpha=max(0, min(100, int(v_bgopacity.get() or 0))) / 100.0,
        )

    def update_preview(*_):
        sel = tree.selection()
        idx = int(sel[0]) if sel else (0 if items else None)
        if idx is None:
            canv.config(image="", text="")
            return
        it = items[idx]
        if not it["label"]:
            canv.config(image="", text="문구가 비어 있습니다")
            return
        try:
            img = render_preview(it["path"], it["label"],
                                 dict(current_opts(), color=color_for(it)))
        except Exception as e:
            canv.config(image="", text=f"미리보기 실패\n{e}")
            return
        if img is None:
            canv.config(image="", text="미리보기를 보려면\npip install pypdfium2 pillow")
            return
        try:
            from PIL import ImageTk
        except ImportError:
            canv.config(image="", text="pip install pillow")
            return
        tkimg = ImageTk.PhotoImage(img)
        preview_img_ref["img"] = tkimg
        canv.config(image=tkimg, text="", width=img.width, height=img.height)

    # ── 실행
    def do_run():
        todo = [it for it in items if it["label"]]
        if not todo:
            messagebox.showwarning(APP_NAME, "찍을 파일이 없습니다.")
            return
        out = Path(v_out.get() or (todo[0]["path"].parent / "번호입력완료"))
        opts = current_opts()
        run_btn.config(state="disabled")

        q = queue.Queue()

        def poll():
            """화면 갱신은 반드시 메인 스레드에서만 수행"""
            try:
                while True:
                    kind, payload = q.get_nowait()
                    if kind == "progress":
                        v_status.set(payload)
                    else:
                        finish(*payload)
                        return
            except queue.Empty:
                pass
            root.after(120, poll)

        def finish(ok, fail, errs):
            v_status.set(f"완료 {ok}건 / 실패 {fail}건")
            run_btn.config(state="normal")
            msg = f"{ok}개 파일을 저장했습니다.\n\n{out}"
            if errs:
                msg += "\n\n[실패]\n" + "\n".join(errs[:10])
            messagebox.showinfo(APP_NAME, msg)
            try:
                if sys.platform == "darwin":
                    os.system(f'open "{out}"')
                elif os.name == "nt":
                    os.startfile(out)
            except Exception:
                pass

        def work():
            ok = fail = 0
            errs = []
            for k, (src, dst, label, col) in enumerate(jobs, 1):
                q.put(("progress", f"처리 중… {k}/{len(jobs)}  {src.name}"))
                try:
                    if dst.resolve() == src.resolve():
                        raise RuntimeError("저장 이름이 원본과 같습니다 "
                                           "(저장 폴더를 바꾸거나 표시를 켜세요)")
                    stamp_pdf(src, dst, label, all_pages=all_pages, color=col, **opts)
                    ok += 1
                except Exception as e:
                    fail += 1
                    errs.append(f"{src.name}: {e}")
            q.put(("done", (ok, fail, errs)))

        # 화면 값은 모두 메인 스레드에서 미리 읽어둡니다
        all_pages = v_all.get()
        jobs = [(it["path"], out / out_name_for(it["path"]), it["label"], color_for(it))
                for it in todo]
        threading.Thread(target=work, daemon=True).start()
        poll()

    run_btn.config(command=do_run)

    # 명령줄로 넘어온 파일/폴더 자동 추가 (드래그 앤 드롭 대용)
    args = []
    for a in sys.argv[1:]:
        p = Path(a)
        args.extend(sorted(p.glob("*.pdf")) if p.is_dir() else [p])
    if args:
        add_paths(args)

    root.mainloop()


if __name__ == "__main__":
    run_gui()
