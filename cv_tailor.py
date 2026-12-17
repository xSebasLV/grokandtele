# -*- coding: utf-8 -*-
"""
HOJA DE VIDA A LA MEDIDA  -  modulo del radar.

Para las mejores ofertas de cada corrida:
  1. La IA adapta la hoja de vida base a la oferta (sin inventar nada).
  2. Se revisa que no aparezcan cifras nuevas que no esten en la base.
  3. Se genera PDF + Word (.docx) y se manda a Telegram con carta y asunto.
  4. La postulacion la envia una persona (no se aplica sola: evita baneos).

La hoja de vida base NO va en el repo (es publico): se lee de los Secrets
  CV_BASE_ES  (markdown, espanol)
  CV_BASE_EN  (markdown, ingles)
Con que exista uno basta; si la oferta esta en el otro idioma, la IA traduce.

Ajustes por Secret (opcionales):
  CV_MIN_SCORE  score minimo para generar hoja de vida   (default 8)
  CV_MAX        maximo de hojas de vida por corrida       (default 3)
"""

import os, re, json, time, datetime, pathlib, tempfile
import requests

CV_BASE_ES = (os.environ.get('CV_BASE_ES') or '').strip()
CV_BASE_EN = (os.environ.get('CV_BASE_EN') or '').strip()

def _int_env(name, default):
    v = (os.environ.get(name) or '').strip()
    try: return int(v) if v else default
    except ValueError: return default

CV_MIN_SCORE = _int_env('CV_MIN_SCORE', 8)
CV_MAX       = _int_env('CV_MAX', 3)
CV_PAUSA_S   = 20     # pausa entre hojas de vida (las respuestas son largas: cuida tokens/minuto)

OUT_DIR = pathlib.Path(tempfile.gettempdir()) / 'cv_out'   # nunca dentro del repo

CV_SYSTEM = (
    "Eres un reclutador tecnico experto en hojas de vida ATS. Recibes la HOJA DE VIDA BASE de un candidato "
    "y una OFERTA. Adapta la hoja de vida a esa oferta.\n"
    "REGLAS ESTRICTAS (romperlas descalifica al candidato en la entrevista):\n"
    "- NO inventes nada: ni empleos, ni empresas, ni fechas, ni titulos, ni certificaciones, ni cifras, "
    "ni herramientas que no esten en la base. Si la oferta pide algo que no esta, NO lo agregues.\n"
    "- Si puedes: reescribir el titular y el perfil profesional apuntando a la oferta; reordenar habilidades y "
    "logros para que lo mas relevante vaya primero; usar las palabras clave EXACTAS de la oferta cuando "
    "describan algo que el candidato si hizo; quitar logros y proyectos poco relevantes.\n"
    "- Conserva nombre, datos de contacto, empleos con sus fechas, educacion, certificaciones e idiomas.\n"
    "- Maximo 2 paginas (unas 550-750 palabras). Una sola columna, sin tablas ni emojis.\n"
    "- Escribe en el IDIOMA indicado.\n"
    "FORMATO de cv_markdown: '# Nombre' en la primera linea, luego titular y contacto en lineas sueltas, "
    "secciones con '## ', cargo/proyecto en una linea con **negrita**, logros con '- '. Nada mas de markdown.\n"
    "Devuelve SOLO JSON valido (sin markdown alrededor) con llaves: "
    "cv_markdown (string), carta (string: correo o propuesta de 5-7 frases en primera persona, en el idioma "
    "indicado, que mencione algo concreto de la oferta y que encaje con la hoja de vida), "
    "asunto (string: asunto del correo, max 12 palabras), "
    "cambios (string: max 25 palabras en espanol, que enfatizaste y que quitaste), "
    "faltantes (string: max 20 palabras en espanol, requisitos de la oferta que el candidato NO tiene; vacio si ninguno)."
)

# ============================================================
#  Idioma de la oferta
# ============================================================
_ES = {'de','la','el','en','para','con','que','los','las','una','del','por','experiencia',
       'conocimientos','requisitos','empresa','trabajo','desarrollo','buscamos','datos'}
_EN = {'the','and','with','for','you','our','we','experience','requirements','skills',
       'work','team','will','your','are','role','data','about'}

def idioma_oferta(lead):
    palabras = re.findall(r'[a-záéíóúñ]+', f"{lead.get('titulo','')} {lead.get('descripcion','')}".lower())
    es = sum(w in _ES for w in palabras); en = sum(w in _EN for w in palabras)
    return 'es' if es > en else 'en'

def base_para(idioma):
    """Devuelve (texto_base, idioma_de_salida). Si falta la base del idioma, usa la otra y la IA traduce."""
    if idioma == 'es': return (CV_BASE_ES or CV_BASE_EN), 'es'
    return (CV_BASE_EN or CV_BASE_ES), 'en'

# ============================================================
#  Control anti-invencion: cifras nuevas que no estan en la base
# ============================================================
def _cifras(txt):
    out = set()
    for m in re.findall(r'\d[\d.,]*%?', txt or ''):
        n = m.rstrip('.,').replace('.', '').replace(',', '')
        if n.rstrip('%'): out.add(n)
    return out

def cifras_nuevas(cv, base):
    return sorted(_cifras(cv) - _cifras(base))

# ============================================================
#  Markdown sencillo -> lineas tipadas
# ============================================================
def _lineas(md):
    for raw in (md or '').splitlines():
        s = raw.strip()
        if not s: continue
        if s.startswith('## '):  yield 'h2', s[3:].strip()
        elif s.startswith('# '): yield 'h1', s[2:].strip()
        elif re.match(r'^[-*•]\s+', s): yield 'li', re.sub(r'^[-*•]\s+', '', s)
        else: yield 'p', s

def _runs(txt):
    """'a **b** c' -> [('a ',False),('b',True),(' c',False)]"""
    partes = re.split(r'(\*\*[^*]+\*\*)', txt)
    return [(p[2:-2], True) if p.startswith('**') and p.endswith('**') else (p, False) for p in partes if p]

# ============================================================
#  PDF (fpdf2)
# ============================================================
_FUENTES = [('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
             '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf')]

def a_pdf(md, ruta):
    from fpdf import FPDF
    pdf = FPDF(format='Letter')
    pdf.set_margins(18, 16, 18)
    pdf.set_auto_page_break(True, 16)
    pdf.add_page()
    fam, uni = 'Helvetica', False
    for reg, bold in _FUENTES:
        if os.path.exists(reg) and os.path.exists(bold):
            pdf.add_font('CV', '', reg); pdf.add_font('CV', 'B', bold); fam, uni = 'CV', True; break

    def txt(s):
        s = s.replace('--', '–')   # en fpdf2 '--' es tachado en modo markdown
        if not uni:
            s = (s.replace('–', '-').replace('—', '-').replace('•', '-')
                  .replace('“', '"').replace('”', '"').replace('’', "'"))
            s = s.encode('latin-1', 'replace').decode('latin-1')
        return s

    ancho = pdf.w - pdf.l_margin - pdf.r_margin
    for tipo, s in _lineas(md):
        if tipo == 'h1':
            pdf.set_font(fam, 'B', 18); pdf.multi_cell(ancho, 9, txt(s), new_x='LMARGIN', new_y='NEXT')
        elif tipo == 'h2':
            pdf.ln(2); pdf.set_font(fam, 'B', 12.5)
            pdf.multi_cell(ancho, 7, txt(s.upper()), new_x='LMARGIN', new_y='NEXT')
            y = pdf.get_y(); pdf.set_draw_color(120, 120, 120); pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
            pdf.ln(1.5)
        elif tipo == 'li':
            pdf.set_font(fam, '', 10.5)
            pdf.cell(5, 5.4, txt('•'))
            pdf.multi_cell(ancho - 5, 5.4, txt(s), markdown=True, align='L', new_x='LMARGIN', new_y='NEXT')
        else:
            pdf.set_font(fam, '', 10.5)
            pdf.multi_cell(ancho, 5.4, txt(s), markdown=True, align='L', new_x='LMARGIN', new_y='NEXT')
    pdf.output(str(ruta))

# ============================================================
#  Word (python-docx)  -> el formato que todo ATS lee
# ============================================================
def a_docx(md, ruta):
    from docx import Document
    from docx.shared import Pt, Cm
    doc = Document()
    for sec in doc.sections:
        sec.left_margin = sec.right_margin = Cm(1.9); sec.top_margin = sec.bottom_margin = Cm(1.6)
    st = doc.styles['Normal']; st.font.name = 'Calibri'; st.font.size = Pt(10.5)
    for tipo, s in _lineas(md):
        if tipo == 'h1':   p = doc.add_heading(level=0); p.add_run(s.replace('**', ''))
        elif tipo == 'h2': p = doc.add_heading(level=1); p.add_run(s.replace('**', ''))
        else:
            p = doc.add_paragraph(style='List Bullet' if tipo == 'li' else None)
            for t, b in _runs(s): p.add_run(t).bold = b
        p.paragraph_format.space_after = Pt(2)
    doc.save(str(ruta))

# ============================================================
#  Telegram
# ============================================================
def _tg_texto(token, chat, msg):
    try:
        requests.post(f'https://api.telegram.org/bot{token}/sendMessage',
            json={'chat_id': chat, 'text': msg[:4000], 'disable_web_page_preview': True}, timeout=20)
    except Exception as e: print('Telegram CV texto:', e)

def _tg_doc(token, chat, ruta):
    try:
        with open(ruta, 'rb') as f:
            requests.post(f'https://api.telegram.org/bot{token}/sendDocument',
                data={'chat_id': chat}, files={'document': (pathlib.Path(ruta).name, f)}, timeout=60)
    except Exception as e: print('Telegram CV archivo:', e)

# ============================================================
#  Principal
# ============================================================
def _slug(s, n=40):
    s = re.sub(r'[^A-Za-z0-9áéíóúñÁÉÍÓÚÑ ]+', ' ', s or '').strip()
    return re.sub(r'\s+', '_', s)[:n].strip('_') or 'oferta'

def _parse(txt):
    c = (txt or '').replace('```json', '').replace('```', '')
    m = re.search(r'\{.*\}', c, re.S)
    return json.loads(m.group(0) if m else c)

def generar_cv(lead, ai_json):
    """Devuelve dict con cv_markdown, carta, asunto, cambios, faltantes, idioma, alertas; o None."""
    base, idioma = base_para(idioma_oferta(lead))
    if not base: return None
    nombre_idioma = 'espanol' if idioma == 'es' else 'ingles'
    user = (f"IDIOMA DE SALIDA: {nombre_idioma}\n\n=== HOJA DE VIDA BASE ===\n{base}\n\n"
            f"=== OFERTA ===\nTITULO: {lead.get('titulo','')}\nEMPRESA: {lead.get('empresa') or 'no dice'}\n"
            f"FUENTE: {lead.get('fuente','')}\nDESCRIPCION: {lead.get('descripcion','')}")
    txt, motor = ai_json(CV_SYSTEM, user, max_tokens=6000)
    if motor == 'ninguno' or not txt: return None
    try:
        r = _parse(txt)
    except Exception as e:
        print('CV parse fail:', str(e)[:120]); return None
    cv = (r.get('cv_markdown') or '').strip()
    if len(cv) < 400 or not cv.startswith('#'):
        print('CV descartado: respuesta incompleta'); return None
    return {'cv_markdown': cv, 'carta': (r.get('carta') or '').strip(), 'asunto': (r.get('asunto') or '').strip(),
            'cambios': (r.get('cambios') or '').strip(), 'faltantes': (r.get('faltantes') or '').strip(),
            'idioma': idioma, 'motor': motor, 'alertas': cifras_nuevas(cv, base)}

def procesar(leads, ai_json, token, chat):
    """Genera y envia hojas de vida para los mejores leads de la corrida. Devuelve cuantas envio."""
    if not (CV_BASE_ES or CV_BASE_EN):
        print('CV: sin CV_BASE_ES / CV_BASE_EN en Secrets, se omite.'); return 0
    if not (token and chat):
        print('CV: sin Telegram, se omite.'); return 0
    top = sorted([l for l in leads if l.get('score', 0) >= CV_MIN_SCORE],
                 key=lambda l: l.get('score', 0), reverse=True)[:CV_MAX]
    if not top: print(f'CV: ninguna oferta con score >= {CV_MIN_SCORE}.'); return 0
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    hechos = 0
    for i, lead in enumerate(top):
        if i: time.sleep(CV_PAUSA_S)
        res = generar_cv(lead, ai_json)
        if not res: continue
        nombre = f"CV_{_slug(lead.get('empresa') or lead.get('titulo'))}_{datetime.date.today():%Y%m%d}"
        pdf, docx_ = OUT_DIR / f'{nombre}.pdf', OUT_DIR / f'{nombre}.docx'
        try: a_pdf(res['cv_markdown'], pdf)
        except Exception as e: print('CV pdf fail:', str(e)[:150]); pdf = None
        try: a_docx(res['cv_markdown'], docx_)
        except Exception as e: print('CV docx fail:', str(e)[:150]); docx_ = None
        if not (pdf or docx_): continue

        alerta = ''
        if res['alertas']:
            alerta = (f"\n⚠️ REVISA ANTES DE ENVIAR: aparecen cifras que no estan en la hoja de vida base: "
                      f"{', '.join(res['alertas'][:8])}\n")
        msg = (f"📄 Hoja de vida a la medida ({lead.get('score')}/10)\n"
               f"{lead.get('titulo','')}" + (f" • {lead['empresa']}" if lead.get('empresa') else '') + "\n"
               f"{lead.get('url','')}\n{alerta}\n"
               f"✏️ Cambios: {res['cambios'] or '-'}\n"
               + (f"❗ No cumple: {res['faltantes']}\n" if res['faltantes'] else '') +
               f"\n📧 Asunto: {res['asunto'] or '-'}\n\n{res['carta']}\n\n"
               "Revisa, y postula tu mismo desde la pagina de la oferta.")
        _tg_texto(token, chat, msg)
        for f in (docx_, pdf):
            if f: _tg_doc(token, chat, f)
        hechos += 1
        print(f"CV enviado: {nombre} ({res['idioma']}, {res['motor']})" + (' [con alertas]' if res['alertas'] else ''))
    return hechos
