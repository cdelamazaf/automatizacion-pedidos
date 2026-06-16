import logging
import json
import re
import os
from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes
from groq import Groq
import gspread
from google.oauth2.service_account import Credentials
from datetime import datetime, timedelta

# ── Config ────────────────────────────────────────────────────────────────────
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
GROQ_API_KEY   = os.environ["GROQ_API_KEY"]
SHEET_ID       = os.environ["SHEET_ID"]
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

# Columnas que usa el bot. Se pasan como expected_headers para que gspread
# no falle si la fila de encabezados tiene celdas vacías o duplicadas.
EXPECTED_HEADERS = [
    "ID", "Cliente", "Categoría", "Descripción",
    "Precio", "Método pago", "Fecha entrega", "Estado",
]

def get_records():
    return pedidos_ws.get_all_records(expected_headers=EXPECTED_HEADERS)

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
        return "No hay pedidos registrados."
    total      = len(records)
    pendientes = sum(1 for r in records if r["Estado"].lower() == "pendiente")
    en_proceso = sum(1 for r in records if r["Estado"].lower() == "en proceso")
    listos     = sum(1 for r in records if r["Estado"].lower() == "listo")
    categorias = list({r["Categoría"] for r in records})
    ultimos    = records[-5:] if len(records) >= 5 else records
    resumen    = " | ".join([f"#{r['ID']} {r['Cliente']} ({r['Categoría']}) ${r['Precio']} entrega:{r['Fecha entrega']}" for r in ultimos])
    return (f"Hoy es {datetime.now().strftime('%d/%m/%Y')}. Total: {total} | Pendientes: {pendientes} | "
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
6. {"accion":"otro","respuesta":"Hola! En qué te puedo ayudar?"}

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
    prompt   = SYSTEM_PROMPT.replace("{contexto}", get_contexto_sheet()).replace("{mensaje}", texto)
    response = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[{"role": "user", "content": prompt}],
        temperature=0
    )
    raw = re.sub(r"```json|```", "", response.choices[0].message.content.strip()).strip()
    return json.loads(raw)


# ── Handler ───────────────────────────────────────────────────────────────────
async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    texto = update.message.text
    logging.info(f"Mensaje: {texto}")
    try:
        data   = interpretar_mensaje(texto)
        accion = data.get("accion")

        if accion == "agregar_pedido":
            cantidad     = int(data.get("cantidad") or 1)
            precio_in    = data.get("precio")
            precio_dado  = str(precio_in).strip() not in ("", "None", "null")
            precio       = int(precio_in) if precio_dado else PRECIO_UNITARIO * cantidad
            nid = agregar_pedido(
                cliente       = data.get("cliente", "Sin nombre"),
                categoria     = data.get("categoria", "General"),
                descripcion   = data.get("descripcion", "figurita personalizada"),
                precio        = precio,
                metodo_pago   = data.get("metodo_pago", "transferencia"),
                fecha_entrega = data.get("fecha_entrega", "por definir"),
            )
            detalle = f" ({cantidad} × ${PRECIO_UNITARIO:,})" if cantidad > 1 and not precio_dado else ""
            msg = (f"✅ Pedido #{nid} registrado!\n"
                   f"👤 {data.get('cliente')}  |  🗂 {data.get('categoria')}\n"
                   f"📝 {data.get('descripcion')}\n"
                   f"💰 ${precio:,}{detalle} — {data.get('metodo_pago')}\n"
                   f"📅 Entrega: {data.get('fecha_entrega')}")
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
