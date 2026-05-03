import logging
import base64
import json
import re
import os
import tempfile
from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes
from groq import Groq
import gspread
from google.oauth2.service_account import Credentials
from datetime import datetime, timedelta

# ── Config desde variables de entorno ─────────────────────────────────────────
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
GROQ_API_KEY   = os.environ["GROQ_API_KEY"]
SHEET_ID       = os.environ["SHEET_ID"]
GOOGLE_CREDENTIALS = os.environ["GOOGLE_CREDENTIALS"]  # contenido del credentials.json

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(format="%(asctime)s - %(levelname)s - %(message)s", level=logging.INFO)

# ── Groq ──────────────────────────────────────────────────────────────────────
client = Groq(api_key=GROQ_API_KEY)

# ── Google Sheets ─────────────────────────────────────────────────────────────
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

# Escribe las credenciales en un archivo temporal para gspread
creds_dict = json.loads(base64.b64decode(GOOGLE_CREDENTIALS).decode())
with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
    json.dump(creds_dict, f)
    creds_path = f.name

creds  = Credentials.from_service_account_file(creds_path, scopes=SCOPES)
gc     = gspread.authorize(creds)
sheet  = gc.open_by_key(SHEET_ID)
pedidos_ws = sheet.worksheet("Pedidos")

# ── Helpers de fecha ──────────────────────────────────────────────────────────
def parsear_fecha(fecha_str: str):
    if not fecha_str or fecha_str.strip().lower() in ("por definir", ""):
        return None
    anio_actual = datetime.now().year
    formatos = ["%d/%m/%Y", "%d/%m/%y", "%d/%m", "%d-%m-%Y", "%d-%m"]
    for fmt in formatos:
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
    records = pedidos_ws.get_all_records()
    if not records:
        return 0
    ids = [int(r["ID"]) for r in records if str(r["ID"]).isdigit()]
    return max(ids) if ids else 0


def agregar_pedido(cliente, categoria, descripcion, precio, metodo_pago, fecha_entrega) -> int:
    nuevo_id  = get_ultimo_id() + 1
    fecha_reg = datetime.now().strftime("%d/%m/%Y %H:%M")
    pedidos_ws.append_row([
        nuevo_id, fecha_reg, cliente.strip().capitalize(),
        categoria.strip().capitalize(), descripcion.strip(),
        precio, metodo_pago.strip(), fecha_entrega.strip(), "pendiente"
    ])
    return nuevo_id


def eliminar_pedido(identificador: str) -> str:
    records = pedidos_ws.get_all_records()
    for i, row in enumerate(records, start=2):
        if str(row["ID"]) == identificador.strip() or identificador.lower() in row["Cliente"].lower():
            pedidos_ws.delete_rows(i)
            return f"Pedido #{row['ID']} de {row['Cliente']} eliminado"
    return f"No encontré ningún pedido con '{identificador}'"


def actualizar_estado(identificador: str, nuevo_estado: str) -> str:
    records = pedidos_ws.get_all_records()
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
    records = pedidos_ws.get_all_records()
    for i, row in enumerate(records, start=2):
        if str(row["ID"]) == identificador.strip() or identificador.lower() in row["Cliente"].lower():
            col = campos_columnas.get(campo.lower())
            if col:
                pedidos_ws.update_cell(i, col, valor)
                return f"Pedido #{row['ID']} de {row['Cliente']} corregido: {campo} → {valor}"
            else:
                return f"No reconozco el campo '{campo}'"
    return f"No encontré ningún pedido de '{identificador}'"


def consultar_pedidos(filtro: str = "todos", valor: str = "") -> str:
    records = pedidos_ws.get_all_records()
    if not records:
        return "No hay pedidos registrados todavía."

    hoy = datetime.now().date()

    if filtro == "proximo":
        con_fecha = [(r, parsear_fecha(r["Fecha entrega"])) for r in records]
        con_fecha = [(r, f) for r, f in con_fecha if f and f >= hoy and r["Estado"].lower() != "entregado"]
        if not con_fecha:
            return "No hay pedidos con fecha de entrega definida próximamente."
        con_fecha.sort(key=lambda x: x[1])
        r, f = con_fecha[0]
        return (
            f"📅 Próximo pedido:\n"
            f"#{r['ID']} — {r['Cliente']} | {r['Categoría']}\n"
            f"   {r['Descripción']}\n"
            f"   💰 ${int(r['Precio']):,} ({r['Método pago']})\n"
            f"   📅 Entrega: {r['Fecha entrega']} | Estado: {r['Estado']}"
        )

    elif filtro == "proximos_n":
        n = int(valor) if valor and valor.isdigit() else 3
        con_fecha = [(r, parsear_fecha(r["Fecha entrega"])) for r in records]
        con_fecha = [(r, f) for r, f in con_fecha if f and f >= hoy and r["Estado"].lower() != "entregado"]
        con_fecha.sort(key=lambda x: x[1])
        seleccionados = con_fecha[:n]
        if not seleccionados:
            return "No hay pedidos con fecha de entrega definida próximamente."
        lineas = [f"📋 Próximos {n} pedidos:"]
        for r, f in seleccionados:
            lineas.append(
                f"\n#{r['ID']} — {r['Cliente']} | {r['Categoría']}\n"
                f"   {r['Descripción']}\n"
                f"   💰 ${int(r['Precio']):,} ({r['Método pago']}) | 📅 {r['Fecha entrega']} | {r['Estado']}"
            )
        return "\n".join(lineas)

    elif filtro == "proxima_semana":
        fin_semana = hoy + timedelta(days=7)
        resultados = []
        for r in records:
            f = parsear_fecha(r["Fecha entrega"])
            if f and hoy <= f <= fin_semana and r["Estado"].lower() != "entregado":
                resultados.append((r, f))
        resultados.sort(key=lambda x: x[1])
        if not resultados:
            return "No hay pedidos para la próxima semana."
        lineas = [f"📋 Pedidos para la próxima semana ({len(resultados)}):"]
        for r, f in resultados:
            lineas.append(
                f"\n#{r['ID']} — {r['Cliente']} | {r['Categoría']}\n"
                f"   {r['Descripción']}\n"
                f"   💰 ${int(r['Precio']):,} ({r['Método pago']}) | 📅 {r['Fecha entrega']} | {r['Estado']}"
            )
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
        lineas.append(
            f"\n#{r['ID']} — {r['Cliente']} | {r['Categoría']}\n"
            f"   {r['Descripción']}\n"
            f"   💰 ${int(r['Precio']):,} ({r['Método pago']}) | 📅 {r['Fecha entrega']} | {r['Estado']}"
        )
    return "\n".join(lineas)


def get_contexto_sheet() -> str:
    records = pedidos_ws.get_all_records()
    if not records:
        return "No hay pedidos registrados."
    total      = len(records)
    pendientes = sum(1 for r in records if r["Estado"].lower() == "pendiente")
    en_proceso = sum(1 for r in records if r["Estado"].lower() == "en proceso")
    listos     = sum(1 for r in records if r["Estado"].lower() == "listo")
    categorias = list({r["Categoría"] for r in records})
    ultimos    = records[-5:] if len(records) >= 5 else records
    resumen    = " | ".join([f"#{r['ID']} {r['Cliente']} ({r['Categoría']}) ${r['Precio']} entrega:{r['Fecha entrega']}" for r in ultimos])
    return (
        f"Hoy es {datetime.now().strftime('%d/%m/%Y')}. "
        f"Total: {total} | Pendientes: {pendientes} | En proceso: {en_proceso} | "
        f"Listos: {listos} | Categorías: {', '.join(categorias)}\n"
        f"Últimos pedidos: {resumen}"
    )


# ── Prompt ────────────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """
Eres el asistente de un negocio chileno de figuritas y manualidades a pedido.
El negocio hace figuritas personalizadas: colegios, personajes, equipos, lo que sea.
Interpreta el mensaje con libertad y responde SOLO con JSON válido, sin texto extra, sin markdown.

Acciones posibles:

1. Agregar pedido:
{"accion":"agregar_pedido","cliente":"Ana","categoria":"Colegio San Benito","descripcion":"1 figurita con logo del colegio","precio":18000,"metodo_pago":"transferencia","fecha_entrega":"15/06"}

2. Eliminar un pedido:
{"accion":"eliminar_pedido","identificador":"Ana"}
{"accion":"eliminar_pedido","identificador":"5"}

3. Corregir un pedido ya registrado:
{"accion":"corregir_pedido","identificador":"Michelle","campo":"precio","valor":"18000"}
{"accion":"corregir_pedido","identificador":"2","campo":"metodo_pago","valor":"Mach"}
Campos válidos: cliente, categoria, descripcion, precio, metodo_pago, fecha_entrega, estado

4. Actualizar estado (estados: pendiente, en proceso, listo, entregado):
{"accion":"actualizar_estado","identificador":"Ana","nuevo_estado":"listo"}

5. Consultar pedidos:
{"accion":"consultar_pedidos","filtro":"proximo","valor":""}
{"accion":"consultar_pedidos","filtro":"proximos_n","valor":"3"}
{"accion":"consultar_pedidos","filtro":"proxima_semana","valor":""}
{"accion":"consultar_pedidos","filtro":"categoria","valor":"Frozen"}
{"accion":"consultar_pedidos","filtro":"estado","valor":"pendiente"}
{"accion":"consultar_pedidos","filtro":"cliente","valor":"Ana"}
{"accion":"consultar_pedidos","filtro":"pendiente_cobro","valor":""}
{"accion":"consultar_pedidos","filtro":"todos","valor":""}

6. Mensaje normal:
{"accion":"otro","respuesta":"Hola! En qué te puedo ayudar?"}

Valores por defecto si no se mencionan:
- Precio: 18000
- Método de pago: transferencia
- Fecha de entrega: por definir
- Descripción: figurita personalizada

Sobre el método de pago:
- "mach" → Mach
- "itaú", "ituau" → Itaú
- "efectivo" → efectivo
- cualquier banco → escríbelo tal como viene

Sobre consultas de fechas:
- "cuál es el próximo pedido" → filtro: proximo
- "próximos 3 pedidos" / "siguientes 3" → filtro: proximos_n, valor: "3"
- "qué tengo para la próxima semana" → filtro: proxima_semana

El cliente es siempre la PERSONA que hace el pedido, no el colegio ni el personaje.

Contexto actual:
{contexto}

Mensaje:
{mensaje}
"""


def interpretar_mensaje(texto: str) -> dict:
    prompt   = SYSTEM_PROMPT.replace("{contexto}", get_contexto_sheet()).replace("{mensaje}", texto)
    response = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[{"role": "user", "content": prompt}],
        temperature=0
    )
    raw = response.choices[0].message.content.strip()
    raw = re.sub(r"```json|```", "", raw).strip()
    return json.loads(raw)


# ── Handler ───────────────────────────────────────────────────────────────────
async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    texto = update.message.text
    logging.info(f"Mensaje: {texto}")
    try:
        data   = interpretar_mensaje(texto)
        accion = data.get("accion")

        if accion == "agregar_pedido":
            nid = agregar_pedido(
                cliente       = data.get("cliente", "Sin nombre"),
                categoria     = data.get("categoria", "General"),
                descripcion   = data.get("descripcion", "figurita personalizada"),
                precio        = int(data.get("precio", 18000)),
                metodo_pago   = data.get("metodo_pago", "transferencia"),
                fecha_entrega = data.get("fecha_entrega", "por definir"),
            )
            msg = (
                f"✅ Pedido #{nid} registrado!\n"
                f"👤 {data.get('cliente')}  |  🗂 {data.get('categoria')}\n"
                f"📝 {data.get('descripcion')}\n"
                f"💰 ${int(data.get('precio', 18000)):,} — {data.get('metodo_pago')}\n"
                f"📅 Entrega: {data.get('fecha_entrega')}"
            )

        elif accion == "eliminar_pedido":
            msg = f"🗑 {eliminar_pedido(data['identificador'])}"

        elif accion == "corregir_pedido":
            msg = f"✏️ {corregir_pedido(data['identificador'], data['campo'], str(data['valor']))}"

        elif accion == "actualizar_estado":
            msg = f"✏️ {actualizar_estado(data['identificador'], data['nuevo_estado'])}"

        elif accion == "consultar_pedidos":
            msg = consultar_pedidos(filtro=data.get("filtro", "todos"), valor=data.get("valor", ""))

        else:
            msg = data.get("respuesta", "En qué te puedo ayudar?")

    except json.JSONDecodeError:
        msg = "Ups, no entendí bien. Puedes repetirlo?"
    except Exception as e:
        logging.error(f"Error: {e}")
        msg = f"Ocurrió un error: {str(e)}"

    await update.message.reply_text(msg)


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    logging.info("Bot corriendo...")
    app.run_polling()

if __name__ == "__main__":
    main()
