import asyncio
import logging
import json
import re
import os
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import Application, MessageHandler, filters, ContextTypes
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
creds  = Credentials.from_service_account_file("credentials.json", scopes=SCOPES)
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


def guardar_pedido_desde_data(data: dict) -> str:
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
    return (f"✅ Pedido #{nid} registrado!\n"
            f"👤 {cliente}  |  🗂 {categoria}\n"
            f"📝 {descripcion}\n"
            f"💰 ${precio:,}{detalle} — {metodo_pago}\n"
            f"📅 Entrega: {fecha_entrega}")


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


def eliminar_pedido(identificador: str) -> str:
    records = get_records()
    for i, row in enumerate(records, start=2):
        if str(row["ID"]) == identificador.strip() or identificador.lower() in row["Cliente"].lower():
            pedidos_ws.delete_rows(i)
            return f"Pedido #{row['ID']} de {row['Cliente']} eliminado"
    return f"No encontré ningún pedido con '{identificador}'"


def actualizar_estado(identificador: str, nuevo_estado: str) -> str:
    records = get_records()
    for i, row in enumerate(records, start=2):
        if str(row["ID"]) == identificador.strip() or identificador.lower() in row["Cliente"].lower():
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


def consultar_pedidos(filtro: str = "todos", valor: str = "") -> str:
    records = get_records()
    if not records:
        return "No hay pedidos registrados todavía."
    hoy = datetime.now().date()

    if filtro == "proximo":
        con_fecha = [(r, parsear_fecha(r["Fecha entrega"])) for r in records]
        con_fecha = [(r, f) for r, f in con_fecha if f and f >= hoy and r["Estado"].lower() != "entregado"]
        if not con_fecha:
            return "No hay pedidos con fecha definida próximamente."
        con_fecha.sort(key=lambda x: x[1])
        r, f = con_fecha[0]
        return (f"📅 Próximo pedido:\n#{r['ID']} — {r['Cliente']} | {r['Categoría']}\n"
                f"   {r['Descripción']}\n   💰 ${int(r['Precio']):,} ({r['Método pago']})\n"
                f"   📅 Entrega: {r['Fecha entrega']} | {r['Estado']}")

    elif filtro == "proximos_n":
        n = int(valor) if valor and valor.isdigit() else 3
        con_fecha = [(r, parsear_fecha(r["Fecha entrega"])) for r in records]
        con_fecha = [(r, f) for r, f in con_fecha if f and f >= hoy and r["Estado"].lower() != "entregado"]
        con_fecha.sort(key=lambda x: x[1])
        seleccionados = con_fecha[:n]
        if not seleccionados:
            return "No hay pedidos con fecha definida próximamente."
        lineas = [f"📋 Próximos {n} pedidos:"]
        for r, f in seleccionados:
            lineas.append(f"\n#{r['ID']} — {r['Cliente']} | {r['Categoría']}\n"
                         f"   {r['Descripción']}\n   💰 ${int(r['Precio']):,} ({r['Método pago']}) | 📅 {r['Fecha entrega']} | {r['Estado']}")
        return "\n".join(lineas)

    elif filtro == "proxima_semana":
        fin = hoy + timedelta(days=7)
        resultados = [(r, parsear_fecha(r["Fecha entrega"])) for r in records]
        resultados = [(r, f) for r, f in resultados if f and hoy <= f <= fin and r["Estado"].lower() != "entregado"]
        resultados.sort(key=lambda x: x[1])
        if not resultados:
            return "No hay pedidos para la próxima semana."
        lineas = [f"📋 Pedidos próxima semana ({len(resultados)}):"]
        for r, f in resultados:
            lineas.append(f"\n#{r['ID']} — {r['Cliente']} | {r['Categoría']}\n"
                         f"   {r['Descripción']}\n   💰 ${int(r['Precio']):,} ({r['Método pago']}) | 📅 {r['Fecha entrega']} | {r['Estado']}")
        return "\n".join(lineas)

    elif filtro == "categoria":
        resultados = [r for r in records if valor.lower() in r["Categoría"].lower()]
        titulo = f"Pedidos de {valor.capitalize()}"
    elif filtro == "estado":
        resultados = [r for r in records if r["Estado"].lower() == valor.lower()]
        titulo = f"Pedidos '{valor}'"
    elif filtro == "cliente":
        resultados = [r for r in records if valor.lower() in r["Cliente"].lower()]
        titulo = f"Pedidos de {valor.capitalize()}"
    elif filtro == "pendiente_cobro":
        resultados = [r for r in records if r["Estado"].lower() in ("listo", "pendiente", "en proceso")]
        titulo = "Pedidos por cobrar"
    else:
        resultados = records
        titulo = f"Todos los pedidos ({len(records)})"

    if not resultados:
        return "No encontré pedidos para ese filtro."
    lineas = [f"📋 {titulo}:"]
    for r in resultados:
        lineas.append(f"\n#{r['ID']} — {r['Cliente']} | {r['Categoría']}\n"
                     f"   {r['Descripción']}\n   💰 ${int(r['Precio']):,} ({r['Método pago']}) | 📅 {r['Fecha entrega']} | {r['Estado']}")
    return "\n".join(lineas)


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


def procesar_texto(texto: str) -> str:
    try:
        data   = interpretar_mensaje(texto)
        accion = data.get("accion")

        if accion == "agregar_pedido":
            return guardar_pedido_desde_data(data)
        elif accion == "eliminar_pedido":
            return f"🗑 {eliminar_pedido(data['identificador'])}"
        elif accion == "corregir_pedido":
            return f"✏️ {corregir_pedido(data['identificador'], data['campo'], str(data['valor']))}"
        elif accion == "actualizar_estado":
            return f"✏️ {actualizar_estado(data['identificador'], data['nuevo_estado'])}"
        elif accion == "cambiar_hoja":
            return seleccionar_hoja(str(data.get("hoja", "")))
        elif accion == "consultar_pedidos":
            return consultar_pedidos(filtro=data.get("filtro", "todos"), valor=data.get("valor", ""))
        else:
            return data.get("respuesta", "En qué te puedo ayudar?")

    except json.JSONDecodeError:
        return "Ups, no entendí bien. Puedes repetirlo?"
    except Exception as e:
        logging.error(f"Error: {e}")
        return f"Ocurrió un error: {str(e)}"


# ── Handlers ──────────────────────────────────────────────────────────────────
async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    texto = update.message.text
    logging.info(f"Mensaje: {texto}")
    msg = await asyncio.to_thread(procesar_texto, texto)
    await update.message.reply_text(msg)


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
    except Exception as e:
        logging.error(f"Error transcribiendo audio: {e}")
        await update.message.reply_text("No pude procesar la nota de voz 😅 ¿Puedes intentar de nuevo?")
        return

    logging.info(f"Audio transcrito: {texto}")
    if not texto:
        await update.message.reply_text("No alcancé a escuchar bien el audio 😅 ¿Puedes repetirlo?")
        return

    respuesta = await asyncio.to_thread(procesar_texto, texto)
    await update.message.reply_text(f"🎙️ \"{texto}\"\n\n{respuesta}")


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, handle_voice))
    logging.info("Bot corriendo...")
    app.run_polling()

if __name__ == "__main__":
    main()
