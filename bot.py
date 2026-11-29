import asyncio
import base64
import logging
import json
import re
import os
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.constants import ChatAction
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
from groq import Groq
import gspread
from google.oauth2.service_account import Credentials
from datetime import datetime, timedelta

# ── Config ────────────────────────────────────────────────────────────────────
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
GROQ_API_KEY   = os.environ["GROQ_API_KEY"]
SHEET_ID       = os.environ["SHEET_ID"]
GROQ_MODEL     = os.environ.get("GROQ_MODEL", "openai/gpt-oss-20b")
WHISPER_MODEL  = os.environ.get("GROQ_WHISPER_MODEL", "whisper-large-v3-turbo")
PRECIO_UNITARIO = 18000   # precio por figurita

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(format="%(asctime)s - %(levelname)s - %(message)s", level=logging.INFO)

# ── Groq ──────────────────────────────────────────────────────────────────────
client = Groq(api_key=GROQ_API_KEY)

# ── Google Sheets ─────────────────────────────────────────────────────────────
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]


def cargar_credenciales():
    # En Railway: variable GOOGLE_CREDENTIALS (JSON directo o en base64).
    # En local: archivo credentials.json (no se sube al repo).
    raw = os.environ.get("GOOGLE_CREDENTIALS", "").strip()
    if raw:
        if not raw.startswith("{"):
            raw = base64.b64decode(raw).decode()
        return Credentials.from_service_account_info(json.loads(raw), scopes=SCOPES)
    return Credentials.from_service_account_file("credentials.json", scopes=SCOPES)


creds  = cargar_credenciales()
gc     = gspread.authorize(creds)
sheet  = gc.open_by_key(SHEET_ID)
pedidos_ws = sheet.worksheet("Pedidos")
hoja_activa = pedidos_ws.title

# Columnas que usa el bot. Se pasan como expected_headers para que gspread
# no falle si la fila de encabezados tiene celdas vacías o duplicadas.
EXPECTED_HEADERS = [
    "ID", "Cliente", "Categoría", "Descripción",
    "Precio", "Método pago", "Fecha entrega", "Estado",
]

HEADERS_ROW = [
    "ID", "Fecha registro", "Cliente", "Categoría", "Descripción",
    "Precio", "Método pago", "Fecha entrega", "Estado",
]
DATOS_IMPORTANTES_PEDIDO = {
    "cliente": "Para quien es el pedido?",
    "descripcion": "Que hay que hacer en el pedido?",
    "fecha_entrega": "Para que fecha es la entrega?",
}


def get_records():
    return pedidos_ws.get_all_records(expected_headers=EXPECTED_HEADERS)


def describir_hoja_actual() -> str:
    return f"{hoja_activa} (posicion {pedidos_ws.index})"


def buscar_hoja(referencia: str):
    ref = texto_o_default(referencia, "").strip()
    if not ref:
        return None, None, None

    match_numero = re.search(r"\b(?:hoja|pagina|pestana)?\s*(\d+)\b", ref, flags=re.IGNORECASE)
    if match_numero:
        numero = int(match_numero.group(1))
        hojas = sheet.worksheets()
        if 1 <= numero <= len(hojas):
            return hojas[numero - 1], numero, None
        return None, numero, f"Hoja {numero}"

    for ws in sheet.worksheets():
        if ws.title.lower() == ref.lower():
            return ws, None, None

    return None, None, ref


def activar_hoja(ws, numero=None) -> str:
    global pedidos_ws, hoja_activa

    pedidos_ws = ws
    hoja_activa = ws.title
    if numero:
        return f"Ahora estoy usando la hoja {numero}: {hoja_activa}"
    return f"Ahora estoy usando la hoja: {hoja_activa}"


def crear_y_activar_hoja(nombre: str) -> str:
    ws = sheet.add_worksheet(title=nombre, rows=1000, cols=len(HEADERS_ROW))
    ws.update("A1:I1", [HEADERS_ROW])
    return activar_hoja(ws)


def seleccionar_hoja(referencia: str) -> str:
    ref = texto_o_default(referencia, "").strip()
    if not ref:
        return "Dime que hoja quieres usar, por ejemplo: hoja 2 o Pedidos."

    ws, numero, _ = buscar_hoja(ref)
    if ws:
        return activar_hoja(ws, numero)

    nombres = ", ".join(ws.title for ws in sheet.worksheets())
    return f"No encontre la hoja '{referencia}'. Hojas disponibles: {nombres}"

# ── Helpers de fecha ──────────────────────────────────────────────────────────
def parsear_fecha(fecha_str: str):
    if not fecha_str or fecha_str.strip().lower() in ("por definir", ""):
        return None
    anio_actual = datetime.now().year
    for fmt in ["%d/%m/%Y", "%d/%m/%y", "%d/%m", "%d-%m-%Y", "%d-%m"]:
        try:
            d = datetime.strptime(fecha_str.strip(), fmt)
            if d.year == 1900:
                d = d.replace(year=anio_actual)
            return d.date()
        except ValueError:
            continue
    return None

# ── Helpers Sheets ────────────────────────────────────────────────────────────
def get_ultimo_id() -> int:
    records = get_records()
    if not records:
        return 0
    ids = [int(r["ID"]) for r in records if str(r["ID"]).isdigit()]
    return max(ids) if ids else 0


def texto_o_default(valor, default: str) -> str:
    if valor is None:
        return default
    texto = str(valor).strip()
    return texto if texto else default


def parsear_precio(valor):
    if valor is None:
        return None
    if isinstance(valor, (int, float)):
        return int(valor)
    solo_digitos = re.sub(r"\D", "", str(valor))
    return int(solo_digitos) if solo_digitos else None


def es_respuesta_afirmativa(texto: str) -> bool:
    return texto.strip().lower() in ("si", "sí", "s", "ok", "dale", "confirmo", "crear", "creala", "créala")


def es_respuesta_negativa(texto: str) -> bool:
    return texto.strip().lower() in ("no", "n", "cancelar", "cancela")


def campos_faltantes_pedido(data: dict) -> list:
    faltantes = []
    for campo in DATOS_IMPORTANTES_PEDIDO:
        valor = texto_o_default(data.get(campo), "")
        if valor.lower() in ("sin nombre", "figurita personalizada", "por definir", "general"):
            faltantes.append(campo)
    return faltantes


def precio_entero(valor) -> int:
    return parsear_precio(valor) or 0


def obtener_pedido_por_id(pedido_id: str):
    pid = str(pedido_id).strip()
    for row in get_records():
        if str(row["ID"]).strip() == pid:
            return row
    return None


def formatear_tarjeta_pedido(r: dict, titulo: str = None) -> str:
    estado = str(r.get("Estado", "pendiente")).strip()
    encabezado = titulo or f"📦 Pedido #{r['ID']}"
    precio = precio_entero(r.get("Precio"))
    return (f"{encabezado}\n"
            f"👤 {r['Cliente']}  |  🗂 {r['Categoría']}\n"
            f"📝 {r['Descripción']}\n"
            f"💰 ${precio:,} — {r['Método pago']}\n"
            f"📅 Entrega: {r['Fecha entrega']}  |  Estado: {estado}")


def guardar_pedido_desde_data_con_id(data: dict):
    cantidad = int(data.get("cantidad") or 1)
    precio_in = data.get("precio")
    precio_parseado = parsear_precio(precio_in)
    precio_dado = precio_parseado is not None
    precio = precio_parseado if precio_dado else PRECIO_UNITARIO * cantidad
    cliente = texto_o_default(data.get("cliente"), "Sin nombre")
    categoria = texto_o_default(data.get("categoria"), "General")
    descripcion = texto_o_default(data.get("descripcion"), "figurita personalizada")
    metodo_pago = texto_o_default(data.get("metodo_pago"), "transferencia")
    fecha_entrega = texto_o_default(data.get("fecha_entrega"), "por definir")
    nid = agregar_pedido(
        cliente=cliente,
        categoria=categoria,
        descripcion=descripcion,
        precio=precio,
        metodo_pago=metodo_pago,
        fecha_entrega=fecha_entrega,
    )
    detalle = f" ({cantidad} × ${PRECIO_UNITARIO:,})" if cantidad > 1 and not precio_dado else ""
    msg = (f"✅ Pedido #{nid} registrado!\n"
           f"👤 {cliente}  |  🗂 {categoria}\n"
           f"📝 {descripcion}\n"
           f"💰 ${precio:,}{detalle} — {metodo_pago}\n"
           f"📅 Entrega: {fecha_entrega}  |  Estado: pendiente")
    return msg, nid


def guardar_pedido_desde_data(data: dict) -> str:
    msg, _ = guardar_pedido_desde_data_con_id(data)
    return msg


def agregar_pedido(cliente, categoria, descripcion, precio, metodo_pago, fecha_entrega) -> int:
    nuevo_id  = get_ultimo_id() + 1
    fecha_reg = datetime.now().strftime("%d/%m/%Y %H:%M")
    cliente = texto_o_default(cliente, "Sin nombre")
    categoria = texto_o_default(categoria, "General")
    descripcion = texto_o_default(descripcion, "figurita personalizada")
    metodo_pago = texto_o_default(metodo_pago, "transferencia")
    fecha_entrega = texto_o_default(fecha_entrega, "por definir")
    pedidos_ws.append_row([
        nuevo_id, fecha_reg, cliente.strip().capitalize(),
        categoria.strip().capitalize(), descripcion.strip(),
        precio, metodo_pago.strip(), fecha_entrega.strip(), "pendiente"
    ])
    return nuevo_id


def coincide_identificador(row: dict, identificador: str) -> bool:
    ident = str(identificador).strip()
    if ident.isdigit():
        return str(row["ID"]).strip() == ident
    return str(row["ID"]).strip() == ident or ident.lower() in str(row["Cliente"]).lower()


def eliminar_pedido(identificador: str) -> str:
    records = get_records()
    for i, row in enumerate(records, start=2):
        if coincide_identificador(row, identificador):
            pedidos_ws.delete_rows(i)
            return f"Pedido #{row['ID']} de {row['Cliente']} eliminado"
    return f"No encontré ningún pedido con '{identificador}'"


def actualizar_estado(identificador: str, nuevo_estado: str) -> str:
    records = get_records()
    for i, row in enumerate(records, start=2):
        if coincide_identificador(row, identificador):
            pedidos_ws.update_cell(i, 9, nuevo_estado)
            return f"Pedido #{row['ID']} de {row['Cliente']} → {nuevo_estado}"
    return f"No encontré ningún pedido con '{identificador}'"


def corregir_pedido(identificador: str, campo: str, valor: str) -> str:
    campos_columnas = {
        "cliente": 3, "categoria": 4, "descripcion": 5,
        "precio": 6, "metodo_pago": 7, "fecha_entrega": 8, "estado": 9
    }
    records = get_records()
    for i, row in enumerate(records, start=2):
        if str(row["ID"]) == identificador.strip() or identificador.lower() in row["Cliente"].lower():
            col = campos_columnas.get(campo.lower())
            if col:
                pedidos_ws.update_cell(i, col, valor)
                return f"Pedido #{row['ID']} de {row['Cliente']} corregido: {campo} → {valor}"
            return f"No reconozco el campo '{campo}'"
    return f"No encontré ningún pedido de '{identificador}'"


PEDIDOS_POR_PAGINA = 6


def recortar_telegram(texto: str, limite: int = 3900) -> str:
    if len(texto) <= limite:
        return texto
    return texto[:limite - 40].rstrip() + "\n\n… (lista acortada por límite de Telegram)"


def _paginar_lista(titulo: str, resultados: list, pagina: int = 0, mas_recientes_primero: bool = False):
    items = list(reversed(resultados)) if mas_recientes_primero else list(resultados)
    total = len(items)
    total_paginas = max(1, (total + PEDIDOS_POR_PAGINA - 1) // PEDIDOS_POR_PAGINA)
    pagina = max(0, min(pagina, total_paginas - 1))
    inicio = pagina * PEDIDOS_POR_PAGINA
    visibles = items[inicio:inicio + PEDIDOS_POR_PAGINA]

    sufijo_pag = f" (pág. {pagina + 1}/{total_paginas})" if total_paginas > 1 else ""
    lineas = [f"📋 {titulo}{sufijo_pag}:"]
    for r in visibles:
        lineas.append(f"\n#{r['ID']} — {r['Cliente']} | {r['Categoría']}\n"
                     f"   {r['Descripción']}\n   💰 ${precio_entero(r['Precio']):,} ({r['Método pago']}) | 📅 {r['Fecha entrega']} | {r['Estado']}")
    return recortar_telegram("\n".join(lineas)), visibles, pagina, total_paginas


def consultar_pedidos_detalle(filtro: str = "todos", valor: str = "", pagina: int = 0):
    records = get_records()
    if not records:
        return "No hay pedidos registrados todavía.", [], 0, 1
    hoy = datetime.now().date()

    if filtro == "proximo":
        con_fecha = [(r, parsear_fecha(str(r.get("Fecha entrega", "")))) for r in records]
        con_fecha = [(r, f) for r, f in con_fecha if f and f >= hoy and str(r.get("Estado", "")).lower() != "entregado"]
        if not con_fecha:
            return "No hay pedidos con fecha definida próximamente.", [], 0, 1
        con_fecha.sort(key=lambda x: x[1])
        r, _ = con_fecha[0]
        return formatear_tarjeta_pedido(r, titulo=f"📅 Próximo pedido (#{r['ID']})"), [r], 0, 1

    elif filtro == "proximos_n":
        n = int(valor) if valor and valor.isdigit() else 3
        con_fecha = [(r, parsear_fecha(str(r.get("Fecha entrega", "")))) for r in records]
        con_fecha = [(r, f) for r, f in con_fecha if f and f >= hoy and str(r.get("Estado", "")).lower() != "entregado"]
        con_fecha.sort(key=lambda x: x[1])
        seleccionados = [r for r, _ in con_fecha[:n]]
        if not seleccionados:
            return "No hay pedidos con fecha definida próximamente.", [], 0, 1
        return _paginar_lista(f"Próximos {n} pedidos", seleccionados, pagina=pagina, mas_recientes_primero=False)

    elif filtro == "proxima_semana":
        fin = hoy + timedelta(days=7)
        resultados = [(r, parsear_fecha(str(r.get("Fecha entrega", "")))) for r in records]
        resultados = [(r, f) for r, f in resultados if f and hoy <= f <= fin and str(r.get("Estado", "")).lower() != "entregado"]
        resultados.sort(key=lambda x: x[1])
        seleccionados = [r for r, _ in resultados]
        if not seleccionados:
            return "No hay pedidos para la próxima semana.", [], 0, 1
        return _paginar_lista(f"Pedidos próxima semana ({len(seleccionados)})", seleccionados, pagina=pagina, mas_recientes_primero=False)

    elif filtro == "activos":
        resultados = [r for r in records if str(r.get("Estado", "")).strip().lower() != "entregado"]
        titulo = f"Pedidos pendientes / activos ({len(resultados)})"
    elif filtro == "categoria":
        resultados = [r for r in records if valor.lower() in str(r.get("Categoría", "")).lower()]
        titulo = f"Pedidos de {valor.capitalize()}"
    elif filtro == "estado":
        resultados = [r for r in records if str(r.get("Estado", "")).strip().lower() == valor.lower()]
        titulo = f"Pedidos '{valor}'"
    elif filtro == "cliente":
        resultados = [r for r in records if valor.lower() in str(r.get("Cliente", "")).lower()]
        titulo = f"Pedidos de {valor.capitalize()}"
    elif filtro == "pendiente_cobro":
        resultados = [r for r in records if str(r.get("Estado", "")).strip().lower() in ("listo", "pendiente", "en proceso")]
        total_cobrar = sum(precio_entero(r.get("Precio")) for r in resultados)
        titulo = f"Pedidos por cobrar ({len(resultados)}) — Total: ${total_cobrar:,}"
    else:
        resultados = records
        titulo = f"Todos los pedidos ({len(records)})"

    if not resultados:
        if filtro in ("activos", "pendiente_cobro"):
            return "No tienes pedidos pendientes 🎉", [], 0, 1
        return "No encontré pedidos para ese filtro.", [], 0, 1
    return _paginar_lista(titulo, resultados, pagina=pagina, mas_recientes_primero=True)


def consultar_pedidos(filtro: str = "todos", valor: str = "") -> str:
    texto, _, _, _ = consultar_pedidos_detalle(filtro=filtro, valor=valor)
    return texto


def get_contexto_sheet() -> str:
    records = get_records()
    if not records:
        return f"Hoja actual: {describir_hoja_actual()}.\nNo hay pedidos registrados."
    total      = len(records)
    pendientes = sum(1 for r in records if r["Estado"].lower() == "pendiente")
    en_proceso = sum(1 for r in records if r["Estado"].lower() == "en proceso")
    listos     = sum(1 for r in records if r["Estado"].lower() == "listo")
    categorias = list({r["Categoría"] for r in records})
    ultimos    = records[-5:] if len(records) >= 5 else records
    resumen    = " | ".join([f"#{r['ID']} {r['Cliente']} ({r['Categoría']}) ${r['Precio']} entrega:{r['Fecha entrega']}" for r in ultimos])
    return (f"Hoja actual: {describir_hoja_actual()}.\n"
            f"Hoy es {datetime.now().strftime('%d/%m/%Y')}. Total: {total} | Pendientes: {pendientes} | "
            f"En proceso: {en_proceso} | Listos: {listos} | Categorías: {', '.join(categorias)}\n"
            f"Últimos pedidos: {resumen}")


# ── Prompt ────────────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """
Eres el asistente de un negocio chileno de figuritas y manualidades a pedido.
Interpreta el mensaje con libertad y responde SOLO con JSON válido, sin texto extra, sin markdown.

Acciones posibles:

1. {"accion":"agregar_pedido","cliente":"Ana","categoria":"Colegio San Benito","descripcion":"3 figuritas","cantidad":3,"precio":null,"metodo_pago":"transferencia","fecha_entrega":"15/06"}
2. {"accion":"eliminar_pedido","identificador":"Ana"}
3. {"accion":"corregir_pedido","identificador":"Ana","campo":"precio","valor":"15000"}
4. {"accion":"actualizar_estado","identificador":"Ana","nuevo_estado":"listo"}
5. {"accion":"consultar_pedidos","filtro":"proximo","valor":""}
   {"accion":"consultar_pedidos","filtro":"proximos_n","valor":"3"}
   {"accion":"consultar_pedidos","filtro":"proxima_semana","valor":""}
   {"accion":"consultar_pedidos","filtro":"categoria","valor":"Frozen"}
   {"accion":"consultar_pedidos","filtro":"estado","valor":"pendiente"}
   {"accion":"consultar_pedidos","filtro":"cliente","valor":"Ana"}
   {"accion":"consultar_pedidos","filtro":"pendiente_cobro","valor":""}
   {"accion":"consultar_pedidos","filtro":"todos","valor":""}
6. {"accion":"cambiar_hoja","hoja":"2"}
   {"accion":"cambiar_hoja","hoja":"Pedidos"}
7. {"accion":"otro","respuesta":"Hola! En qué te puedo ayudar?"}

cantidad = número de figuritas que pide (default 1).
precio: SOLO si el cliente menciona un precio explícito (el total que paga). Si NO lo menciona, déjalo en null; el sistema calcula 18000 × cantidad automáticamente.
Otros defaults si no se mencionan: metodo_pago=transferencia, fecha_entrega=por definir, descripcion=figurita personalizada
Método de pago: acepta Mach, Itaú, efectivo, transferencia, cualquier banco
Estados válidos: pendiente, en proceso, listo, entregado
Campos corregibles: cliente, categoria, descripcion, precio, metodo_pago, fecha_entrega, estado
El cliente es la PERSONA que pide, no el colegio ni personaje.

Contexto actual:
{contexto}

Mensaje:
{mensaje}
"""


def interpretar_mensaje(texto: str) -> dict:
    cambio_hoja = interpretar_cambio_hoja(texto)
    if cambio_hoja:
        return cambio_hoja

    pedido_simple = interpretar_pedido_simple(texto)
    if pedido_simple:
        return pedido_simple

    prompt   = SYSTEM_PROMPT.replace("{contexto}", get_contexto_sheet()).replace("{mensaje}", texto)
    response = client.chat.completions.create(
        model=GROQ_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
        response_format={"type": "json_object"},
    )
    raw = re.sub(r"```json|```", "", response.choices[0].message.content.strip()).strip()
    return json.loads(raw)


def interpretar_cambio_hoja(texto: str):
    patrones = [
        r"\b(?:cambia|cambiar|cambialo|cámbialo|usar|usa|trabaja|trabajar|pon|selecciona|ve)\b.*\b(?:hoja|pagina|página|pestana|pestaña)\s+([\w\s-]+)",
        r"\b(?:hoja|pagina|página|pestana|pestaña)\s+(\d+)\b",
    ]
    for patron in patrones:
        match = re.search(patron, texto, flags=re.IGNORECASE)
        if match:
            hoja = match.group(1).strip()
            hoja = re.sub(r"\b(?:del|de la|de el|excel|sheet|google|archivo)\b.*$", "", hoja, flags=re.IGNORECASE).strip()
            return {"accion": "cambiar_hoja", "hoja": hoja}
    return None


def interpretar_pedido_simple(texto: str):
    lineas = [linea.strip() for linea in texto.splitlines() if linea.strip()]
    if len(lineas) < 3:
        return None

    precio = None
    precio_idx = None
    for i, linea in enumerate(lineas):
        if "$" in linea or re.search(r"\b\d{1,3}(?:[.\s]\d{3})+\b", linea):
            precio = parsear_precio(linea)
            precio_idx = i
            break

    entrega = None
    entrega_idx = None
    for i, linea in enumerate(lineas):
        match = re.search(r"\b(?:entrega|retiro)\b[:\s-]*(.+)", linea, flags=re.IGNORECASE)
        if match:
            entrega = match.group(1).strip()
            entrega_idx = i
            break

    if precio is None or entrega is None:
        return None

    detalle_lineas = [linea for i, linea in enumerate(lineas) if i not in (0, precio_idx, entrega_idx)]
    descripcion = " ".join(detalle_lineas) if detalle_lineas else "figurita personalizada"

    return {
        "accion": "agregar_pedido",
        "cliente": lineas[0],
        "categoria": "Personalizado",
        "descripcion": descripcion,
        "cantidad": 1,
        "precio": precio,
        "metodo_pago": "transferencia",
        "fecha_entrega": entrega,
    }


# ── Audio / Voz (Groq Whisper) ───────────────────────────────────────────────
WHISPER_PROMPT = (
    "Pedidos en español de Chile de figuritas y manualidades. "
    "Métodos de pago: transferencia, Mach, Itaú, efectivo, BancoEstado."
)


def transcribir_audio(audio_bytes: bytes, nombre_archivo: str = "nota_voz.ogg") -> str:
    if nombre_archivo.lower().endswith(".oga"):
        nombre_archivo = nombre_archivo[:-4] + ".ogg"
    transcription = client.audio.transcriptions.create(
        file=(nombre_archivo, audio_bytes),
        model=WHISPER_MODEL,
        language="es",
        prompt=WHISPER_PROMPT,
        temperature=0,
    )
    texto = transcription if isinstance(transcription, str) else getattr(transcription, "text", "")
    return (texto or "").strip()


# ── Menú fijo y botones rápidos ───────────────────────────────────────────────
BTN_SEMANA     = "📅 Esta semana"
BTN_PENDIENTES = "📋 Pendientes"
BTN_POR_COBRAR = "💰 Por cobrar"
BTN_EXCEL      = "📊 Abrir Excel"

MENU_PRINCIPAL = ReplyKeyboardMarkup(
    [
        [KeyboardButton(BTN_SEMANA), KeyboardButton(BTN_PENDIENTES)],
        [KeyboardButton(BTN_POR_COBRAR), KeyboardButton(BTN_EXCEL)],
    ],
    resize_keyboard=True,
)

FILTROS_REFRESCABLES = {"proxima_semana", "activos", "pendiente_cobro", "todos"}


def url_excel() -> str:
    return f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/edit#gid={pedidos_ws.id}"


def botones_pedido(pedido_id, estado: str = "pendiente") -> InlineKeyboardMarkup:
    pid = str(pedido_id).strip()
    est = (estado or "pendiente").strip().lower()
    if est == "entregado":
        return InlineKeyboardMarkup([[
            InlineKeyboardButton("↩️ Volver a listo", callback_data=f"card_est:{pid}:listo"),
        ]])
    if est == "listo":
        return InlineKeyboardMarkup([[
            InlineKeyboardButton("📦 Entregado", callback_data=f"card_est:{pid}:entregado"),
            InlineKeyboardButton("🗑 Borrar", callback_data=f"card_del_ask:{pid}"),
        ]])
    fila1 = []
    if est != "en proceso":
        fila1.append(InlineKeyboardButton("🔧 En proceso", callback_data=f"card_est:{pid}:en proceso"))
    fila1.append(InlineKeyboardButton("✅ Listo", callback_data=f"card_est:{pid}:listo"))
    fila1.append(InlineKeyboardButton("📦 Entregado", callback_data=f"card_est:{pid}:entregado"))
    fila2 = [InlineKeyboardButton("🗑 Borrar", callback_data=f"card_del_ask:{pid}")]
    return InlineKeyboardMarkup([fila1, fila2])


def botones_confirmar_borrado(pedido_id, origen: str = "card", filtro: str = "", pagina: int = 0) -> InlineKeyboardMarkup:
    pid = str(pedido_id).strip()
    if origen == "list":
        cb_ok = f"ldo:{filtro}:{pagina}:{pid}"
        cb_no = f"ldn:{filtro}:{pagina}"
    else:
        cb_ok = f"card_del_ok:{pid}"
        cb_no = f"card_del_no:{pid}"
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(f"❗ Sí, borrar #{pid}", callback_data=cb_ok),
        InlineKeyboardButton("↩️ Cancelar", callback_data=cb_no),
    ]])


def botones_lista_pedidos(registros: list, filtro: str, pagina: int = 0, total_paginas: int = 1):
    if not registros:
        return None
    if len(registros) == 1 and total_paginas == 1:
        r = registros[0]
        return botones_pedido(r["ID"], r.get("Estado", "pendiente"))
    if filtro not in FILTROS_REFRESCABLES:
        return None

    activos = [r for r in registros if str(r.get("Estado", "")).strip().lower() != "entregado"]
    filas = []
    for r in activos:
        pid = str(r["ID"]).strip()
        cliente = str(r.get("Cliente", "")).strip()
        cliente_corto = (cliente[:12] + "…") if len(cliente) > 13 else cliente
        est = str(r.get("Estado", "")).strip().lower()
        if est == "listo":
            filas.append([
                InlineKeyboardButton(f"📦 Entregado #{pid} {cliente_corto}", callback_data=f"le:{filtro}:{pagina}:{pid}:entregado"),
                InlineKeyboardButton("🗑", callback_data=f"lda:{filtro}:{pagina}:{pid}"),
            ])
        else:
            filas.append([
                InlineKeyboardButton(f"✅ Listo #{pid} {cliente_corto}", callback_data=f"le:{filtro}:{pagina}:{pid}:listo"),
                InlineKeyboardButton("📦 Entregar", callback_data=f"le:{filtro}:{pagina}:{pid}:entregado"),
                InlineKeyboardButton("🗑", callback_data=f"lda:{filtro}:{pagina}:{pid}"),
            ])

    if total_paginas > 1:
        nav = []
        if pagina > 0:
            nav.append(InlineKeyboardButton("⬅️ Anterior", callback_data=f"lp:{filtro}:{pagina - 1}"))
        nav.append(InlineKeyboardButton(f"{pagina + 1} / {total_paginas}", callback_data="noop"))
        if pagina < total_paginas - 1:
            nav.append(InlineKeyboardButton("Siguiente ➡️", callback_data=f"lp:{filtro}:{pagina + 1}"))
        filas.append(nav)

    return InlineKeyboardMarkup(filas) if filas else None


def procesar_texto(texto: str):
    try:
        limpio = texto.strip()
        if limpio == BTN_SEMANA:
            msg, regs, pag, total_p = consultar_pedidos_detalle("proxima_semana")
            return msg, botones_lista_pedidos(regs, "proxima_semana", pag, total_p)
        if limpio == BTN_PENDIENTES:
            msg, regs, pag, total_p = consultar_pedidos_detalle("activos")
            return msg, botones_lista_pedidos(regs, "activos", pag, total_p)
        if limpio == BTN_POR_COBRAR:
            msg, regs, pag, total_p = consultar_pedidos_detalle("pendiente_cobro")
            return msg, botones_lista_pedidos(regs, "pendiente_cobro", pag, total_p)
        if limpio == BTN_EXCEL:
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("📊 Abrir Google Sheets", url=url_excel())]])
            return f"📊 Hoja activa: {hoja_activa}\nToca el botón para abrir el Excel:", kb

        data   = interpretar_mensaje(texto)
        accion = data.get("accion")

        if accion == "agregar_pedido":
            msg, nid = guardar_pedido_desde_data_con_id(data)
            return msg, botones_pedido(nid, "pendiente")
        elif accion == "eliminar_pedido":
            return f"🗑 {eliminar_pedido(data['identificador'])}", None
        elif accion == "corregir_pedido":
            return f"✏️ {corregir_pedido(data['identificador'], data['campo'], str(data['valor']))}", None
        elif accion == "actualizar_estado":
            return f"✏️ {actualizar_estado(data['identificador'], data['nuevo_estado'])}", None
        elif accion == "cambiar_hoja":
            return seleccionar_hoja(str(data.get("hoja", ""))), None
        elif accion == "consultar_pedidos":
            filtro = data.get("filtro", "todos")
            valor  = data.get("valor", "")
            msg, regs, pag, total_p = consultar_pedidos_detalle(filtro=filtro, valor=valor)
            return msg, botones_lista_pedidos(regs, filtro, pag, total_p)
        else:
            return data.get("respuesta", "En qué te puedo ayudar?"), None

    except json.JSONDecodeError:
        return "Ups, no entendí bien. Puedes repetirlo?", None
    except gspread.exceptions.APIError:
        logging.exception("Error de Google Sheets procesando: %r", texto)
        return "No pude conectarme con el Excel 😅 Espera un minuto y vuelve a intentarlo.", None
    except Exception:
        logging.exception("Error procesando: %r", texto)
        return "Algo salió mal y no pude hacerlo 😅 ¿Puedes intentarlo de nuevo con otras palabras?", None


# ── Handlers ──────────────────────────────────────────────────────────────────
async def enviar_con_menu(update: Update, context: ContextTypes.DEFAULT_TYPE, texto: str, inline_kb=None):
    texto_seguro = recortar_telegram(texto)
    if inline_kb is not None:
        await update.message.reply_text(texto_seguro, reply_markup=inline_kb)
        if not context.chat_data.get("menu_mostrado"):
            context.chat_data["menu_mostrado"] = True
            await update.message.reply_text("👇 También tienes el menú rápido abajo.", reply_markup=MENU_PRINCIPAL)
    else:
        context.chat_data["menu_mostrado"] = True
        await update.message.reply_text(texto_seguro, reply_markup=MENU_PRINCIPAL)


async def handle_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.chat_data["menu_mostrado"] = True
    await update.message.reply_text(
        "🌸 ¡Hola! Puedes mandarme pedidos por texto o nota de voz.\n\n"
        "Usa los botones de abajo para revisar tus pedidos o abrir el Excel al tiro 👇",
        reply_markup=MENU_PRINCIPAL,
    )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    texto = update.message.text
    logging.info(f"Mensaje: {texto}")
    msg, inline_kb = await asyncio.to_thread(procesar_texto, texto)
    await enviar_con_menu(update, context, msg, inline_kb)


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    media = update.message.voice or update.message.audio
    if not media:
        return

    await update.message.chat.send_action(ChatAction.TYPING)

    try:
        tg_file = await context.bot.get_file(media.file_id)
        audio_bytes = bytes(await tg_file.download_as_bytearray())
        nombre_archivo = getattr(media, "file_name", None) or "nota_voz.ogg"
        texto = await asyncio.to_thread(transcribir_audio, audio_bytes, nombre_archivo)
    except Exception:
        logging.exception("Error transcribiendo audio")
        await update.message.reply_text("No pude procesar la nota de voz 😅 ¿Puedes intentar de nuevo?")
        return

    logging.info(f"Audio transcrito: {texto}")
    if not texto:
        await update.message.reply_text("No alcancé a escuchar bien el audio 😅 ¿Puedes repetirlo?")
        return

    respuesta, inline_kb = await asyncio.to_thread(procesar_texto, texto)
    await enviar_con_menu(update, context, f"🎙️ \"{texto}\"\n\n{respuesta}", inline_kb)


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query or not query.data:
        return

    partes = query.data.split(":")
    tipo = partes[0]

    try:
        if tipo == "card_est" and len(partes) == 3:
            pid, nuevo_estado = partes[1], partes[2]
            res = await asyncio.to_thread(actualizar_estado, pid, nuevo_estado)
            pedido = await asyncio.to_thread(obtener_pedido_por_id, pid)
            await query.answer(res)
            if pedido:
                await query.edit_message_text(
                    formatear_tarjeta_pedido(pedido, titulo=f"📦 Pedido #{pedido['ID']}"),
                    reply_markup=botones_pedido(pid, pedido.get("Estado", nuevo_estado)),
                )
            else:
                await query.edit_message_text(f"✏️ {res}")

        elif tipo == "card_del_ask" and len(partes) == 2:
            pid = partes[1]
            await query.answer("Confirma si deseas borrar este pedido")
            await query.edit_message_reply_markup(reply_markup=botones_confirmar_borrado(pid, "card"))

        elif tipo == "card_del_ok" and len(partes) == 2:
            pid = partes[1]
            res = await asyncio.to_thread(eliminar_pedido, pid)
            await query.answer("Pedido eliminado")
            await query.edit_message_text(f"🗑 {res}")

        elif tipo == "card_del_no" and len(partes) == 2:
            pid = partes[1]
            pedido = await asyncio.to_thread(obtener_pedido_por_id, pid)
            await query.answer("Borrado cancelado")
            if pedido:
                await query.edit_message_reply_markup(
                    reply_markup=botones_pedido(pid, pedido.get("Estado", "pendiente"))
                )
            else:
                await query.edit_message_reply_markup(reply_markup=None)

        elif tipo == "lp" and len(partes) == 3:
            filtro, pagina = partes[1], int(partes[2])
            msg, regs, pag, total_p = await asyncio.to_thread(consultar_pedidos_detalle, filtro, "", pagina)
            await query.answer()
            await query.edit_message_text(msg, reply_markup=botones_lista_pedidos(regs, filtro, pag, total_p))

        elif tipo == "le" and len(partes) == 5:
            filtro, pagina, pid, nuevo_estado = partes[1], int(partes[2]), partes[3], partes[4]
            res = await asyncio.to_thread(actualizar_estado, pid, nuevo_estado)
            msg, regs, pag, total_p = await asyncio.to_thread(consultar_pedidos_detalle, filtro, "", pagina)
            await query.answer(res)
            await query.edit_message_text(msg, reply_markup=botones_lista_pedidos(regs, filtro, pag, total_p))

        elif tipo == "lda" and len(partes) == 4:
            filtro, pagina, pid = partes[1], int(partes[2]), partes[3]
            await query.answer(f"¿Seguro que quieres borrar el pedido #{pid}?")
            await query.edit_message_reply_markup(
                reply_markup=botones_confirmar_borrado(pid, "list", filtro, pagina)
            )

        elif tipo == "ldo" and len(partes) == 4:
            filtro, pagina, pid = partes[1], int(partes[2]), partes[3]
            res = await asyncio.to_thread(eliminar_pedido, pid)
            msg, regs, pag, total_p = await asyncio.to_thread(consultar_pedidos_detalle, filtro, "", pagina)
            await query.answer(res)
            await query.edit_message_text(msg, reply_markup=botones_lista_pedidos(regs, filtro, pag, total_p))

        elif tipo == "ldn" and len(partes) == 3:
            filtro, pagina = partes[1], int(partes[2])
            msg, regs, pag, total_p = await asyncio.to_thread(consultar_pedidos_detalle, filtro, "", pagina)
            await query.answer("Borrado cancelado")
            await query.edit_message_text(msg, reply_markup=botones_lista_pedidos(regs, filtro, pag, total_p))

        elif tipo == "noop":
            await query.answer()

        else:
            await query.answer()

    except BadRequest as e:
        if "message is not modified" in str(e).lower():
            await query.answer()
        else:
            logging.error(f"Error Telegram callback: {e}")
            await query.answer("No pude actualizar el mensaje.", show_alert=True)
    except Exception:
        logging.exception("Error en callback: %s", query.data)
        await query.answer("No pude actualizar el pedido 😅 Intenta de nuevo en un momento.", show_alert=True)


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler(["start", "menu"], handle_start))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, handle_voice))
    logging.info("Bot corriendo...")
    app.run_polling()

if __name__ == "__main__":
    main()
