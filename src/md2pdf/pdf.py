# /// script
# dependencies = ["reportlab", "pillow", "pypdf", "svglib", "pygments", "pyphen"]
# ///
"""Convierte un archivo de texto en PDF.

  uv run pdf.py <entrada.txt> [-f columnas|simple|cuadernillo] [--color] [-o salida.pdf]

Texto de entrada: `# ` titulo, `## ` seccion, `### ` subseccion, parrafos separados por una
linea en blanco, bloques de `- ` vinetas, bloques de `> ` cita (sangrados), y `**negrita**`,
`*italica*` o `_italica_`, `[texto](url)` y `codigo` dentro del texto. El resto se copia tal cual.

Con --fuentes fuentes.pdf (doc de learn), una cita a una fuente de `## Fuentes` pasa a ser su numero,
arriba, a la mitad del tamano del texto y al 55% de opacidad. La bibliografia sale del documento y va
a fuentes.pdf, con las fuentes numeradas y sus enlaces completos.

Un bloque ```lenguaje [rotulo] ... ``` es codigo: monoespaciado, con los saltos de linea tal cual
y resaltado en grises (palabras clave en negrita; comentarios en italica y gris oscuro, igual
que los textos entre comillas). El rotulo, si
esta, va en una franja arriba. Con --color el resaltado lleva ademas colores. En dos columnas, un
bloque con alguna linea que no entra en la columna ocupa todo el ancho, como una tabla; las lineas
que no entran ni asi siguen abajo, sangradas. Se corta entre lineas, tras MIN_LINES o mas.

Un bloque `![epigrafe](diagrama.svg)` inserta un diagrama o una imagen (PNG, JPG, WebP) centrado en la pagina, con la ruta
relativa al archivo de entrada. Las imagenes que no son SVG salen en grises sin --color. Las
imagenes remotas (http o https) se descargan. De una que no se puede traer, o en medio del texto,
sale su texto alternativo como enlace. En dos columnas interrumpe ambas: el texto anterior se reparte
parejo arriba y el siguiente sigue debajo. Sin --color, un SVG con colores es un error.

Un bloque de tabla (`| a | b |`, con `|---|---|` como segunda linea) ocupa todo el ancho, igual que
un diagrama. Se corta entre filas, tras MIN_LINES filas o mas, y repite el encabezado en la pagina
siguiente.

Un `<details><summary>..</summary>texto</details>` en una sola linea (respuesta de quiz o de un
escenario, con o sin atributos como `class="girar"`) se imprime sin desplegable y boca abajo (girado
180 grados, al 90% de opacidad y con 8 de margen arriba y abajo), para leerlo solo dando vuelta la
pagina. Si va pegado a las lineas de arriba (las opciones), se separa solo. Las demas
marcas `<details>` se descartan y el `<summary>` queda como linea en negrita.

La primera pagina lleva la fecha de hoy (dd/mm/aaaa) arriba a la derecha, dentro del margen, al 80%
de opacidad y con el tamano del cuerpo.

Cada `## `, `### ` y `#### ` lleva en el margen su numero de seccion (1, 1.1, 1.1.1, ...), para poder
citarla. `#### ` (y mas profundos) tiene el estilo de `### `.

Un bloque que no llega a mostrar MIN_LINES lineas empieza en la columna o pagina siguiente, y un
titulo (o un parrafo todo en negrita) va pegado al comienzo de lo que le sigue. Si aun asi una
pagina termina con un titulo o un bloque recien empezado, el script sale con error.

  columnas     A4, dos columnas, justificado (por defecto)
  simple       A4, una columna, justificado
  cuadernillo  paginas A5 impuestas de a dos por hoja A4 apaisada, en orden de cuadernillo:
               imprimir doble faz volteando por el borde corto, doblar al medio
"""
import argparse, datetime, io, re, sys, tempfile
from pathlib import Path

from reportlab.graphics import shapes
from reportlab.graphics.shapes import Drawing
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.pagesizes import A4, A5
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import BalancedColumns, BaseDocTemplate, Flowable, Frame, FrameBreak, NextPageTemplate, PageTemplate, Paragraph, Table
from svglib.svglib import svg2rlg

MARGIN, GUTTER, BODY, HEAD = 0.6 * inch, 0.3 * inch, 12, 14
NEEDED = 72  # lo minimo que debe quedar en la pagina para empezar el texto siguiente
MIN_LINES = 3  # lineas que un bloque cortado debe mostrar antes del corte
DATE_ALPHA = 0.8  # fecha de la primera pagina
REF_SIZE, REF_ALPHA, REF_GAP = 7, 0.45, 6  # numero de seccion en el margen
CELL, CELL_PAD = BODY - 2, 5
CODE, CODE_LEADING, CODE_PAD, LABEL = 8.5, 10.5, 5, 7.5
CODE_GRAY = "#555555"  # comentarios y textos entre comillas, sin --color
LAST_DRAWN = {}  # pagina -> ultimo elemento dibujado en ella
TIMEOUT, MAX_DOWNLOAD = 15, 20 * 1024 * 1024  # por imagen remota: segundos y bytes
CODE_WORDS = set()  # palabras escritas como `codigo`, que no se parten en silabas


# caracteres que Helvetica no tiene
MISSING = {"→": "->", "←": "<-", "≥": ">=", "≤": "<=", "≠": "!="}


def plain(s):
    for c, r in MISSING.items():
        s = s.replace(c, r)
    return s


def escape(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def inline(s):
    # el codigo se aparta antes, para que sus * y [] queden literales
    codes = []

    def keep(m):
        codes.append(m.group(1))
        CODE_WORDS.update(re.findall(r"\w+", m.group(1)))
        return f"\x00{len(codes) - 1}\x00"

    s = escape(plain(re.sub(r"`([^`]+)`", keep, s)))
    urls = []

    def link(m):
        # la url se aparta para que sus _ queden literales
        urls.append(m.group(2))
        return f'<a href="\x02{len(urls) - 1}\x02" color="#1a5fb4">{m.group(1)}</a>'

    # una imagen que no se inserta (remota o en medio del texto) queda como enlace con su texto
    s = re.sub(r"\[!\[([^\]]*)\]\([^)\s]+\)\]\(([^)\s]+)\)", lambda m: f"[{m[1] or 'imagen'}]({m[2]})", s)
    s = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)", lambda m: f"[{m[1] or 'imagen'}]({m[2]})", s)
    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, s)
    s = re.sub(r"\*\*(.+?)\*\*(?!\*)", r"<b>\1</b>", s)
    s = re.sub(r"\*(.+?)\*", r"<i>\1</i>", s)
    # `_` solo en los bordes de una palabra, y sin cruzar las etiquetas ya puestas
    s = re.sub(r"(?<!\w)_(?![\s_])((?:<(\w+)\b[^>]*>.*?</\2>|[^<])+?)(?<![\s_])_(?!\w)", r"<i>\1</i>", s)
    s = re.sub("\x02(\\d+)\x02", lambda m: urls[int(m.group(1))], s)
    s = re.sub("\x03([\\d,]+)\x03", lambda m: cite_marks(m.group(1).split(",")), s).replace("\x04", "")
    return re.sub(r"\x00(\d+)\x00", lambda m: f'<font face="Courier">{escape(plain(codes[int(m.group(1))]))}</font>', s)


CITE_ALPHA = 0.55  # numero de cita de los doc de learn
BIBLIOGRAPHY = re.compile(r"(?m)^## (?:Fuentes|Bibliograf[ií]a|Referencias)\s*$")
LINK = re.compile(r"(?<!!)\[([^\]]+)\]\(([^)\s]+)\)")


def cite_marks(numbers):
    """Numeros de cita arriba, a la mitad del tamano del texto."""
    return f'<super size="50%" rise="50%"><font color="rgba(0,0,0,{CITE_ALPHA})">{",".join(numbers)}</font></super>'


def citations(text):
    """Doc de learn: un enlace a una fuente de la bibliografia pasa a ser el numero de esa fuente.
    Entre parentesis el numero reemplaza al texto del enlace (y a los parentesis, si solo hay citas);
    en la prosa el texto queda y el numero va detras. Una cita sin enlace, (Apellido, ...), tambien
    pasa a ser el numero si el apellido es de una sola fuente. En la bibliografia cada fuente lleva su
    numero y su enlace completo a la vista. Devuelve el texto sin la bibliografia y la bibliografia
    aparte, o None si no la hay."""
    m = BIBLIOGRAPHY.search(text)
    if not m:
        return text, None
    end = re.search(r"(?m)^## ", text[m.end():])
    body, biblio, rest = text[:m.start()], text[m.start():m.end() + (end.start() if end else len(text))], text[m.end() + end.start():] if end else ""
    number, authors, n = {}, {}, 0

    def source(line):
        nonlocal n
        if not re.match(r"\s*[-*] ", line):
            return line
        n += 1
        for url in LINK.findall(line):
            number.setdefault(url[1], n)
        # el autor es lo que va antes de la primera coma, punto o enlace
        author = re.split(r",|\. |\[", re.sub(r"^\s*[-*] ", "", line), maxsplit=1)[0]
        for name in set(re.findall(r"\b[A-ZÁÉÍÓÚÑ][\w'-]{2,}", author)):
            authors.setdefault(name, set()).add(n)
        item = LINK.sub(lambda l: f"{l[1]} [{l[2]}]({l[2]})", re.sub(r"^\s*[-*] ", "", line))
        return f"{n}. \x04{item}"

    biblio = "\n".join(source(l) for l in biblio.split("\n")[1:])
    title = re.search(r"(?m)^# (.+)$", body)
    biblio = f"# Fuentes{': ' + title[1].strip() if title else ''}\n{biblio}"
    cited = lambda url: url in number

    def parenthesis(p):
        space, inside = p.group(1), p.group(2)
        links = [l for l in LINK.finditer(inside) if cited(l[2])]
        if not links:
            # cita sin enlace: (Apellido, ...)
            name = re.match(r"([A-ZÁÉÍÓÚÑ][\w'-]+),", inside)
            sources = authors.get(name[1], ()) if name else ()
            return f"\x03{next(iter(sources))}\x03" if len(sources) == 1 else p.group(0)
        if not re.sub(r"[\s,;]|\by\b", "", LINK.sub(lambda l: "" if cited(l[2]) else l[0], inside)):
            # solo citas: el numero va pegado a la palabra de antes
            return "\x03" + ",".join(dict.fromkeys(str(number[l[2]]) for l in links)) + "\x03"
        return space + "(" + LINK.sub(lambda l: f"\x03{number[l[2]]}\x03" if cited(l[2]) else l[0], inside) + ")"

    # el texto de un enlace puede tener parentesis
    body = re.sub(r"( ?)\(((?:\[[^\]]*\]\([^)\s]*\)|[^()])*)\)", parenthesis, body)
    body = LINK.sub(lambda l: f"{l[1]}\x03{number[l[2]]}\x03" if cited(l[2]) else l[0], body)
    return body + rest, biblio


class Block(Paragraph):
    def split(self, aW, aH):
        return [] if aH < MIN_LINES * self.style.leading else super().split(aW, aH)

    def draw(self):
        LAST_DRAWN[self.canv.getPageNumber()] = self
        super().draw()


UPSIDE_OPACITY = 0.9  # opacidad de la respuesta girada
UPSIDE_MARGIN_Y = 8   # margen arriba y abajo de la respuesta girada, en puntos


class Upside(Flowable):
    """Un parrafo girado 180 grados, al 90% de opacidad y con 8 de margen arriba y abajo: se lee
    dando vuelta la pagina."""

    def __init__(self, para):
        super().__init__()
        self.para = para

    def wrap(self, aW, aH):
        self.width, self.height = aW, self.para.wrap(aW, 1e6)[1]
        return self.width, self.height + 2 * UPSIDE_MARGIN_Y + self.para.style.spaceAfter

    def draw(self):
        LAST_DRAWN[self.canv.getPageNumber()] = self
        c = self.canv
        c.saveState()
        c.setFillAlpha(UPSIDE_OPACITY)
        c.translate(self.width, self.height + UPSIDE_MARGIN_Y)
        c.rotate(180)
        self.para.drawOn(c, 0, 0)
        c.restoreState()


class Head(Block):
    """Titulo o rotulo: va pegado a lo que le sigue. `ref` es su numero de seccion."""
    ref = None

    def draw(self):
        if self.ref:
            self.draw_ref()
        super().draw()

    def draw_ref(self):
        """En el margen de la pagina mas cercano, sobre la linea base de la primera linea. Va antes
        que el titulo para que al extraer el texto del PDF quede "2.1 Titulo"."""
        c = self.canv
        y = self.height - self.style.fontSize
        c.saveState()
        c.setFont("Helvetica", REF_SIZE)
        c.setFillAlpha(REF_ALPHA)
        if c.absolutePosition(0, 0)[0] > c._pagesize[0] / 2:
            c.drawString(self.width + REF_GAP, y, self.ref)
        else:
            c.drawRightString(-REF_GAP, y, self.ref)
        c.restoreState()


class Kept(Flowable):
    """Titulos con lo que les sigue. Se corta como su ultimo elemento, nunca antes de el."""

    def __init__(self, heads, next):
        super().__init__()
        self.heads, self.next = heads, next

    def getSpaceBefore(self):
        return self.heads[0].getSpaceBefore()

    def getSpaceAfter(self):
        return self.next.getSpaceAfter()

    def layout(self, width):
        """Cada titulo con la altura a la que termina, medida desde arriba."""
        y, out = 0, []
        for head, following in zip(self.heads, self.heads[1:] + [self.next]):
            y += head.wrap(width, 1000)[1]
            out.append((head, y))
            y += max(head.getSpaceAfter(), following.getSpaceBefore())
        return out, y

    def wrap(self, aW, aH):
        self.width = aW
        self.heads_h = self.layout(aW)[1]
        self.height = self.heads_h + self.next.wrapOn(self.canv, aW, aH - self.heads_h)[1]
        return aW, self.height

    def split(self, aW, aH):
        heads_h = self.layout(aW)[1]
        parts = self.next.splitOn(self.canv, aW, aH - heads_h)
        if not parts:
            return []
        first = Kept(self.heads, parts[0])
        first.canv = self.canv
        first.wrap(aW, aH)
        del first.canv
        return [first, *parts[1:]]

    def draw(self):
        # si lo que sigue se centra en la pagina, los titulos bajan con el
        pad = getattr(self.next, "pad", 0)
        for head, y in self.layout(self.width)[0]:
            head.drawOn(self.canv, 0, self.height - y - pad)
        self.next.drawOn(self.canv, 0, 0)


def keep_with_next(story):
    out, heads = [], []
    for f in story:
        if isinstance(f, Head):
            heads.append(f)
        elif heads:
            out.append(Kept(heads, f))
            heads = []
        else:
            out.append(f)
    return out + heads


def check_page_ends():
    problems = []
    for page in sorted(LAST_DRAWN)[:-1]:
        f = LAST_DRAWN[page]
        if isinstance(f, Head):
            problems.append(f"pagina {page}: termina con el titulo \"{f.getPlainText()}\"")
        elif isinstance(f, Block) and getattr(f, "_JustifyLast", 0) and len(f.blPara.lines) < MIN_LINES:
            problems.append(f"pagina {page}: bloque cortado tras {len(f.blPara.lines)} lineas: \"{f.getPlainText()[:60]}\"")
    if problems:
        raise SystemExit("cortes al final de pagina:\n" + "\n".join(problems))


def has_color(node):
    for attr in ("fillColor", "strokeColor"):
        c = getattr(node, attr, None)
        if c is not None and max(c.red, c.green, c.blue) - min(c.red, c.green, c.blue) > 0.01:
            return True
    return any(has_color(child) for child in getattr(node, "contents", []))


def prepare_svg(path):
    """svglib no resuelve `currentColor` ni dibuja `marker-end`, y sin esto el PDF pierde lineas y puntas de flecha."""
    import math, os, tempfile
    text = Path(path).read_text(encoding="utf-8").replace("currentColor", "#000000")

    def arrow(m):
        tag = m.group(0)
        if "marker-end" not in tag:
            return tag
        n = {k: float(v) for k, v in re.findall(r'\b(x1|y1|x2|y2)="([-\d.]+)"', tag)}
        sw = re.search(r'stroke-width="([\d.]+)"', tag)
        stroke = re.search(r'stroke="([^"]+)"', tag)
        if len(n) < 4:
            return tag
        s = 8 * (float(sw.group(1)) if sw else 1) / 10
        a = math.atan2(n["y2"] - n["y1"], n["x2"] - n["x1"])
        pts = []
        for dx, dy in ((-9, -5), (1, 0), (-9, 5)):
            pts.append(f"{n['x2'] + s * (dx * math.cos(a) - dy * math.sin(a)):.2f},{n['y2'] + s * (dx * math.sin(a) + dy * math.cos(a)):.2f}")
        tag = re.sub(r'\s*marker-end="[^"]*"', "", tag)
        return f'{tag}<polygon points="{" ".join(pts)}" fill="{stroke.group(1) if stroke else "#000000"}"/>'

    text = re.sub(r"<line\b[^>]*/>", arrow, text)
    fd, tmp = tempfile.mkstemp(suffix=".svg")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    return tmp


def raster(path, color):
    """Una foto o captura (PNG, JPG, WebP...) como dibujo, a 96 px por pulgada. Sin color, en grises."""
    from PIL import Image
    with Image.open(path) as source:
        # la transparencia se aplana sobre blanco: al pasar a grises saldria negra
        rgba = source.convert("RGBA")
    image = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba).convert("RGB" if color else "L")
    w, h = image.width * 0.75, image.height * 0.75
    drawing = Drawing(w, h)
    drawing.add(shapes.Image(0, 0, w, h, image))
    return drawing


def svg(path, color):
    tmp = prepare_svg(path)
    try:
        drawing = svg2rlg(tmp)
    finally:
        Path(tmp).unlink(missing_ok=True)
    if drawing is None:
        raise SystemExit(f"no se pudo leer el SVG: {path}")
    if not color and has_color(drawing):
        raise SystemExit(f"{path} tiene colores: redibujalo en grises o pasa --color")
    return drawing


def diagram(path, caption, max_w, max_h, color, style):
    drawing = (svg if path.suffix.lower() == ".svg" else raster)(path, color)
    k = min(1, max_w / drawing.width, max_h / drawing.height)
    drawing.scale(k, k)
    drawing.width, drawing.height = drawing.width * k, drawing.height * k
    return drawing, Paragraph(inline(caption), style) if caption else None


def download(url, folder):
    """Guarda una imagen remota en `folder`. El tipo sale del contenido: muchas URL no llevan extension."""
    from urllib.request import Request, urlopen
    with urlopen(Request(url, headers={"User-Agent": "md2pdf"}), timeout=TIMEOUT) as response:
        data = response.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise OSError("la imagen pesa demasiado")
    path = Path(folder) / ("imagen.svg" if data.lstrip().startswith(b"<") and b"<svg" in data[:4096] else "imagen")
    path.write_bytes(data)
    return path


class Figures(Flowable):
    """Diagramas apilados que no se separan. Si lo que sigue no entra en el resto de la pagina,
    se centran en ese espacio."""
    GAP, AFTER = 6, 8
    spaceBefore = spaceAfter = 10

    def __init__(self, figures, page_h):
        super().__init__()
        self.figures, self.page_h, self.last = figures, page_h, False

    def height_for(self, width):
        h = 0
        for drawing, caption in self.figures:
            h += 2 * self.GAP + drawing.height
            if caption:
                h += caption.wrap(width, 1000)[1] + self.AFTER
        return h

    def wrap(self, aW, aH):
        self.width, self.content_h = aW, self.height_for(aW)
        left = aH - self.content_h
        self.pad = left / 2 if 0 < left and (self.last or left < NEEDED) else 0
        return aW, self.content_h + 2 * self.pad

    def split(self, aW, aH):
        if self.height_for(aW) <= self.page_h or len(self.figures) == 1:
            return []
        parts = [Figures([f], self.page_h) for f in self.figures]
        parts[-1].last = self.last
        return parts

    def draw(self):
        LAST_DRAWN[self.canv.getPageNumber()] = self
        y = self.content_h + self.pad
        for drawing, caption in self.figures:
            y -= self.GAP + drawing.height
            drawing.drawOn(self.canv, (self.width - drawing.width) / 2, y)
            y -= self.GAP
            if caption:
                h = caption.wrap(self.width, 1000)[1]
                y -= h
                caption.drawOn(self.canv, 0, y)
                y -= self.AFTER


COURIER = {(False, False): "Courier", (True, False): "Courier-Bold",
           (False, True): "Courier-Oblique", (True, True): "Courier-BoldOblique"}


def highlight(source, lang, color):
    """Las lineas del codigo como listas de (texto, fuente, color)."""
    from pygments.lexers import TextLexer, get_lexer_by_name
    from pygments.styles import get_style_by_name
    from pygments.token import Comment, String
    from pygments.util import ClassNotFound
    try:
        lexer = get_lexer_by_name(lang or "text")
    except ClassNotFound:
        lexer = TextLexer()
    style = get_style_by_name("default")
    lines = [[]]
    for ttype, text in lexer.get_tokens(plain(source.expandtabs(4))):
        st = style.style_for_token(ttype)
        font = COURIER[bool(st["bold"]), bool(st["italic"])]
        if color:
            ink = "#" + st["color"] if st["color"] else "#000000"
        else:
            ink = CODE_GRAY if ttype in Comment or ttype in String else "#000000"
        for i, part in enumerate(text.split("\n")):
            if i:
                lines.append([])
            if part:
                lines[-1].append((part, font, ink))
    while lines and not lines[-1]:
        lines.pop()
    return lines


def longest(lines):
    return max((sum(len(t) for t, _, _ in l) for l in lines), default=0)


def code_chars(width):
    return int((width - 2 * CODE_PAD) / stringWidth("x", "Courier", CODE))


class Code(Flowable):
    """Bloque de codigo. Las lineas que no entran siguen abajo, sangradas."""
    spaceBefore, spaceAfter = 6, 9

    def __init__(self, lines, label, wide=False):
        super().__init__()
        self.lines, self.label, self.wide = lines, label, wide

    def visual(self, width):
        n, out = code_chars(width), []
        for line in self.lines:
            text = "".join(t for t, _, _ in line)
            indent = " " * min(len(text) - len(text.lstrip(" ")) + 2, n // 2)
            row, used = [], 0
            for t, font, ink in line:
                while t:
                    if used == n:
                        out.append(row)
                        row, used = [(indent, "Courier", "#000000")], len(indent)
                    take = t[:n - used]
                    row.append((take, font, ink))
                    used += len(take)
                    t = t[len(take):]
            out.append(row)
        return out

    def label_h(self):
        return LABEL + 6 if self.label else 0

    def wrap(self, aW, aH):
        self.width, self.rows = aW, self.visual(aW)
        self.height = len(self.rows) * CODE_LEADING + 2 * CODE_PAD + self.label_h()
        return aW, self.height

    def split(self, aW, aH):
        rows = self.visual(aW)
        n = int((aH - 2 * CODE_PAD - self.label_h()) / CODE_LEADING)
        if n < MIN_LINES or n >= len(rows):
            return []
        rest = re.sub(r"( \(sigue\))?$", " (sigue)", self.label, count=1) if self.label else None
        return [Code(rows[:n], self.label, self.wide), Code(rows[n:], rest, self.wide)]

    def draw(self):
        LAST_DRAWN[self.canv.getPageNumber()] = self
        c, top = self.canv, self.height
        c.saveState()
        c.setLineWidth(0.5)
        c.setStrokeColor("#999999")
        if self.label:
            top -= self.label_h()
            c.setFillColor("#e6e6e6")
            c.rect(0, top, self.width, self.label_h(), stroke=0, fill=1)
            c.setFillColor("#000000")
            c.setFont("Helvetica", LABEL)
            c.drawString(CODE_PAD, top + 3.5, plain(self.label))
        c.rect(0, 0, self.width, self.height, stroke=1, fill=0)
        y = top - CODE_PAD - CODE
        for row in self.rows:
            x = CODE_PAD
            for t, font, ink in row:
                c.setFont(font, CODE)
                c.setFillColor(ink)
                c.drawString(x, y, t)
                x += stringWidth(t, font, CODE)
            y -= CODE_LEADING
        c.restoreState()


def fences(text):
    """Saca los bloques ``` del texto (pueden tener lineas en blanco) y deja en su lugar \x01n\x01."""
    out, blocks, cur = [], [], None
    for line in text.replace("\r", "").split("\n"):
        if cur is None and line.lstrip().startswith("```"):
            info = line.strip()[3:].split(None, 1)
            cur = (info[0] if info else "", info[1] if len(info) > 1 else None, [])
        elif cur is not None and line.strip().startswith("```"):
            blocks.append((cur[0], cur[1], "\n".join(cur[2])))
            out += ["", f"\x01{len(blocks) - 1}\x01", ""]
            cur = None
        elif cur is not None:
            cur[2].append(line)
        else:
            out.append(line)
    if cur is not None:
        raise SystemExit(f"bloque de codigo sin cerrar: ```{cur[0]}")
    return "\n".join(out), blocks


class Grid(Table):
    """Tabla de ancho completo. Cortada, muestra al menos MIN_LINES filas antes del corte."""

    def split(self, aW, aH):
        parts = super().split(aW, aH)
        return parts if parts and parts[0]._nrows - 1 >= MIN_LINES else []

    def draw(self):
        LAST_DRAWN[self.canv.getPageNumber()] = self
        super().draw()


def table_rows(lines):
    """Las filas de un bloque `| a | b |` sin la linea separadora, o None si no es una tabla."""
    if len(lines) < 2 or "|" not in lines[0] or "|" not in lines[1]:
        return None
    if not re.fullmatch(r"\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?", lines[1]):
        return None
    rows = [[c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", l.strip("|"))] for l in lines[:1] + lines[2:]]
    n = max(map(len, rows))
    return [r + [""] * (n - len(r)) for r in rows]


def col_widths(rows, total):
    """Reparte todo el ancho segun el texto de cada columna, sin bajar de su palabra mas larga si se puede."""
    def width(s):
        return stringWidth(s, "Helvetica-Bold", CELL)

    # el texto visible: de un link cuenta el rotulo, no la url
    rows = [[re.sub(r"\[([^\]]+)\]\([^)\s]+\)", r"\1", c).replace("*", "").replace("`", "") for c in row] for row in rows]
    full = [max(width(c) for c in col) + 2 * CELL_PAD for col in zip(*rows)]
    if sum(full) <= total:
        return [w * total / sum(full) for w in full]
    least = [min(max(width(w) for c in col for w in c.split() or [""]), 60) + 2 * CELL_PAD for col in zip(*rows)]
    spare = total - sum(least)
    if spare <= 0:
        return [w * total / sum(least) for w in least]
    slack = sum(full) - sum(least)
    return [m + spare * (f - m) / slack for m, f in zip(least, full)]


def grid(rows, total, cell, head):
    data = [[Paragraph(inline(c), head if i == 0 else cell) for c in row] for i, row in enumerate(rows)]
    return Grid(data, colWidths=col_widths(rows, total), repeatRows=1, spaceBefore=16, spaceAfter=18, style=[
        ("BACKGROUND", (0, 0), (-1, 0), "#e6e6e6"),
        ("BACKGROUND", (0, 1), (-1, -1), "#ffffff"),
        ("GRID", (0, 0), (-1, -1), 0.5, "#999999"),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), CELL_PAD),
        ("RIGHTPADDING", (0, 0), (-1, -1), CELL_PAD),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ])


def is_wide(f):
    return isinstance(f, (Figures, Grid)) or isinstance(f, Code) and f.wide


def bands(story, cols):
    """Reparte el texto entre diagramas y tablas en columnas parejas; cada uno queda entre dos tramos."""
    out, text = [], []

    def flush():
        if text:
            out.append(BalancedColumns(text[:], nCols=cols, needed=NEEDED, innerPadding=GUTTER, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0))
            text.clear()

    for f in story:
        if is_wide(f) or isinstance(f, Kept) and is_wide(f.next):
            flush()
            out.append(f)
        else:
            text.append(f)
    flush()
    return out


def story_from(text, body, head, sub, title_style, quote, figure, table, code, page_h, simple=False):
    title, story = None, []
    text, codes = fences(text)
    section, subsection, point = 0, 0, 0

    def numbered(style, ref, line):
        h = Head(inline(line), style)
        h.ref = ref
        return h

    # una respuesta <details> pegada a las lineas de arriba (opciones de un quiz) es su propio bloque
    text = re.sub(r"(?<!\n)\n(<details[^\n]*</details>[ \t]*)(?=\n|$)", r"\n\n\1", text.replace("\r", ""))
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [l.strip() for l in block.splitlines()]
        if simple and all(re.fullmatch(r"-{3,}", l) for l in lines):
            continue  # regla horizontal: en una columna no se imprime
        if all(re.match(r"[-*] ", l) for l in lines):
            story += [Block(inline(l[2:]), ParagraphStyle("l", parent=body, leftIndent=10), bulletText="•") for l in lines]
            continue
        if all(re.match(r"\d+[.)] ", l) for l in lines):
            # lista numerada: el numero va en negrita y entre parentesis, "(2)"
            style = ParagraphStyle("n", parent=body, leftIndent=18, bulletIndent=0, bulletFontName="Helvetica-Bold")
            if "\x04" in block:
                # bibliografia de learn: sin justificar ni separar en silabas, asi los enlaces largos se parten donde haga falta
                style = ParagraphStyle("f", parent=style, alignment=TA_LEFT, hyphenationLang=None)
            story += [Block(inline(l.split(" ", 1)[1]), style, bulletText=f"({l.split('.')[0].split(')')[0]})") for l in lines]
            continue
        if len(lines) == 1 and re.fullmatch(r"\x01\d+\x01", lines[0]):
            story.append(code(*codes[int(lines[0][1:-1])]))
            continue
        rows = table_rows(lines)
        if rows:
            story.append(table(rows))
            continue
        line = " ".join(lines)
        det = re.fullmatch(r"<details(?:\s[^>]*)?><summary>.*?</summary>(.*)</details>", line, re.S)
        if det:
            # respuesta de quiz: sin desplegable, boca abajo, se lee dando vuelta la pagina
            story.append(Upside(Block(inline(det.group(1).strip()), ParagraphStyle("u", parent=body, alignment=TA_LEFT))))
            continue
        if re.fullmatch(r"</?details>", line):
            continue
        summ = re.fullmatch(r"<summary>(.*)</summary>", line)
        if summ:
            story.append(Head(inline(f"**{summ.group(1)}**"), body))
            continue
        # imagen sola en su bloque, con o sin enlace
        fig = (re.fullmatch(r"\[!\[([^\]]*)\]\(((?:(?!\]\().)+)\)\]\([^)\s]+\)", line)
               or re.fullmatch(r"!\[([^\]]*)\]\(((?:(?!\]\().)+)\)", line))
        f = figure(*fig.groups()) if fig else None
        if f:
            # diagramas seguidos van juntos, uno debajo del otro
            if story and isinstance(story[-1], Figures):
                story[-1].figures.append(f)
            else:
                story.append(Figures([f], page_h))
        elif all(l.startswith(">") for l in lines):
            story.append(Block(inline(" ".join(l[1:].strip() for l in lines)), quote))
        elif re.match(r"#{4,} ", line):
            # cuarto nivel o mas: mismo estilo que ###, numerado debajo de el
            point += 1
            story.append(numbered(sub, f"{section}.{subsection}.{point}", line.split(" ", 1)[1]))
        elif line.startswith("### "):
            subsection, point = subsection + 1, 0
            story.append(numbered(sub, f"{section}.{subsection}", line[4:]))
        elif line.startswith("## "):
            section, subsection, point = section + 1, 0, 0
            story.append(numbered(head, str(section), line[3:]))
        elif line.startswith("# ") and title is None and not story:
            title = Head(inline(line[2:]), title_style)
        elif re.fullmatch(r"\*\*[^*]+\*\*", line):
            story.append(Head(inline(line), body))
        else:
            story.append(Block(inline(line), body))
    # el parrafo que presenta un diagrama va pegado arriba de el
    for i in range(1, len(story)):
        if isinstance(story[i], Figures) and type(story[i - 1]) is Block and not getattr(story[i - 1], "bulletText", None):
            story[i - 1].__class__ = Head
    if simple:
        # el parrafo de entrada de una seccion que cae justo antes de otro titulo va pegado a ese titulo
        for i in range(2, len(story)):
            if isinstance(story[i], Head) and type(story[i - 1]) is Block and isinstance(story[i - 2], Head):
                story[i - 1].__class__ = Head
    return title, story


def frame(x, y, w, h):
    return Frame(x, y, w, h, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)


def syllables(word, _es=[]):
    if not _es:
        import pyphen
        _es.append(pyphen.Pyphen(lang="es_ES"))
    return [] if word in CODE_WORDS else _es[0].iterate(word)


def render(text, out, cols, pagesize, base, color, margin=MARGIN, informe=False):
    """`informe`: jerarquia tipografica de los PDF de informe-cambios (titulo 32, seccion 22, subseccion 12,5, cuerpo 10)."""
    LAST_DRAWN.clear()
    if informe:
        body = ParagraphStyle("b", fontName="Helvetica", fontSize=10, leading=15.5,
                              alignment=TA_JUSTIFY, spaceAfter=8, hyphenationLang=syllables)
        head = ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=22, leading=25.3,
                              spaceBefore=14, spaceAfter=8)
        sub = ParagraphStyle("s", parent=head, fontSize=12.5, leading=16, spaceBefore=8, spaceAfter=4)
        title_style = ParagraphStyle("t", parent=head, fontSize=32, leading=36.8, spaceBefore=0, spaceAfter=14)
    else:
        body = ParagraphStyle("b", fontName="Helvetica", fontSize=BODY, leading=BODY * 1.125,
                              alignment=TA_JUSTIFY, spaceAfter=5, hyphenationLang=syllables)
        head = ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=HEAD, leading=HEAD * 1.14,
                              spaceBefore=2, spaceAfter=5)
        sub = ParagraphStyle("s", parent=head, fontSize=BODY, leading=BODY * 1.2)
        title_style = head
    quote = ParagraphStyle("q", parent=body, leftIndent=12)
    caption = ParagraphStyle("c", parent=body, fontName="Helvetica-Oblique", fontSize=BODY - 2,
                             leading=(BODY - 2) * 1.2, alignment=TA_CENTER, spaceAfter=8)
    cell = ParagraphStyle("td", fontName="Helvetica", fontSize=CELL, leading=CELL * 1.2, alignment=TA_LEFT)
    cell_head = ParagraphStyle("th", parent=cell, fontName="Helvetica-Bold")
    W, H = pagesize

    def table(rows):
        return grid(rows, W - 2 * margin, cell, cell_head)

    def figure(caption_text, source):
        """None si es una imagen remota que no se pudo traer: queda como enlace."""
        def draw(path):
            return diagram(path, caption_text, W - 2 * margin, (H - 2 * margin) * 0.6, color, caption)

        if not re.match(r"https?:", source, re.I):
            return draw(base / source)
        with tempfile.TemporaryDirectory() as folder:
            try:
                return draw(download(source, folder))
            except Exception as e:  # red, HTTP, formato o SVG roto: nada de eso corta la conversion
                print(f"no se pudo traer {source}: {e}", file=sys.stderr)
                return None

    col_w = (W - 2 * margin - GUTTER * (cols - 1)) / cols

    def code(lang, label, source):
        lines = highlight(source, lang, color)
        return Code(lines, label, wide=cols > 1 and longest(lines) > code_chars(col_w))

    title, story = story_from(text, body, head, sub, title_style, quote, figure, table, code, H - 2 * margin, simple=cols == 1)
    if story and isinstance(story[-1], Figures):
        story[-1].last = True
    has_wide = any(is_wide(f) for f in story)
    # el titulo va pegado a lo que le sigue, asi nunca queda solo en una pagina
    inline_title = title is not None and (cols == 1 or has_wide)
    story = keep_with_next(([title] if inline_title else []) + story)

    def columns(top):
        return [frame(margin + i * (col_w + GUTTER), margin, col_w, top - margin) for i in range(cols)]

    fecha = datetime.date.today().strftime("%d/%m/%Y")

    def page_number(canvas, doc):
        canvas.setFont("Helvetica", 8)
        canvas.drawCentredString(W / 2, margin / 2, str(doc.page))
        if doc.page == 1:
            # fecha solo en la primera pagina: arriba a la derecha, dentro del margen, tamano del cuerpo
            canvas.saveState()
            canvas.setFont("Helvetica", body.fontSize)
            canvas.setFillAlpha(DATE_ALPHA)
            canvas.drawRightString(W - margin, H - margin / 2 - body.fontSize / 3, fecha)
            canvas.restoreState()

    templates = [PageTemplate(id="rest", frames=columns(H - margin), onPage=page_number)]
    if cols > 1 and has_wide:
        templates = [PageTemplate(id="bands", frames=[Frame(margin, margin, W - 2 * margin, H - 2 * margin, 0, 0, 0, 0, id="full")], onPage=page_number)]
        story = bands(story, cols)
    elif title and not inline_title:
        title_h = title_style.leading + title_style.spaceAfter + 4
        first = [frame(margin, H - margin - title_h, W - 2 * margin, title_h)] + columns(H - margin - title_h)
        templates.insert(0, PageTemplate(id="first", frames=first, onPage=page_number))
        story = [title, NextPageTemplate("rest"), FrameBreak()] + story
    doc = BaseDocTemplate(out, pagesize=pagesize, pageTemplates=templates)
    doc.build(story)
    check_page_ends()
    return doc.page


def booklet(src, out):
    from pypdf import PageObject, PdfReader, PdfWriter, Transformation
    pages = PdfReader(src).pages
    w, h = A5
    n = -(-len(pages) // 4) * 4
    sheets = PdfWriter()
    for i in range(n // 2):
        # caras alternadas: frente (ultima, primera), dorso (segunda, penultima), ...
        left, right = (n - 1 - i, i) if i % 2 == 0 else (i, n - 1 - i)
        side = PageObject.create_blank_page(width=2 * w, height=h)
        for k, x in ((left, 0), (right, w)):
            if k < len(pages):
                side.merge_transformed_page(pages[k], Transformation().translate(x, 0))
        sheets.add_page(side)
    sheets.write(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("entrada", type=Path)
    ap.add_argument("-f", "--formato", choices=["columnas", "simple", "cuadernillo"], default="columnas")
    ap.add_argument("--color", action="store_true", help="admite diagramas a color y resalta el codigo con colores")
    ap.add_argument("--margen", type=float, default=MARGIN / inch, help="margen de la pagina, en pulgadas")
    ap.add_argument("--fuentes", type=Path, help="doc de learn: las citas pasan a numeros y la bibliografia va a este PDF")
    ap.add_argument("-o", "--salida", type=Path)
    a = ap.parse_args()
    out = str(a.salida or a.entrada.with_suffix(".pdf"))
    text = a.entrada.read_text(encoding="utf-8-sig")
    base = a.entrada.resolve().parent
    sources = None
    if a.fuentes:
        text, sources = citations(text)
    if a.formato == "cuadernillo":
        buf = io.BytesIO()
        render(text, buf, 1, A5, base, a.color, margin=0.5 * inch)
        buf.seek(0)
        booklet(buf, out)
    else:
        cols = 2 if a.formato == "columnas" else 1
        margin = a.margen * inch
        for t, o in [(text, out)] + ([(sources, str(a.fuentes))] if sources else []):
            # una columna y una sola pagina: jerarquia tipografica de informe-cambios, si sigue entrando en una
            if render(t, o, cols, A4, base, a.color, margin=margin) == 1 and cols == 1:
                try:
                    if render(t, o, cols, A4, base, a.color, margin=margin, informe=True) != 1:
                        raise ValueError
                except Exception:
                    render(t, o, cols, A4, base, a.color, margin=margin)
    print(out)


if __name__ == "__main__":
    main()
