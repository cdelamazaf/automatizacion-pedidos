# 🌸 Floreria Bot

Bot de Telegram con IA para gestionar pedidos de un negocio de figuritas y manualidades. Interpreta mensajes en lenguaje natural, registra pedidos en Google Sheets y responde consultas sobre el negocio.

---

## ¿Qué puede hacer?

Tu mamá le escribe al bot en Telegram como si fuera un mensaje normal y el bot entiende y actúa:

| Mensaje | Acción |
|---|---|
| "la señora Ana pidió una figurita del Colegio San Benito" | Registra el pedido con precio estándar ($18.000) |
| "María pidió 2 de Frozen para el 20, paga por Mach" | Registra con método de pago Mach |
| "el pedido de Ana está listo" | Cambia el estado en el sheet |
| "cambia el precio de Ana a 15000" | Corrige el pedido |
| "elimina el pedido de Pedro" | Borra el pedido del sheet |
| "cuántos pedidos de Frozen tengo" | Consulta por categoría |
| "cuál es el próximo pedido" | Muestra el más cercano por fecha |
| "qué tengo para la próxima semana" | Lista pedidos de los próximos 7 días |
| "cuánto me deben" | Muestra pedidos sin entregar |

---

## Stack

- **Python** — lenguaje principal
- **python-telegram-bot** — conexión con Telegram
- **Groq (Llama 3.3 70b)** — IA para interpretar mensajes en lenguaje natural
- **gspread** — lectura y escritura en Google Sheets
- **Railway** — hosting del bot 24/7

---

## Estructura del proyecto

```
floreria-bot/
├── bot.py              # Código principal del bot
├── credentials.json    # Credenciales de Google (no compartir)
├── requirements.txt    # Dependencias Python
├── railway.json        # Configuración de Railway
└── README.md
```

---

## Setup local

### 1. Clonar el repo

```bash
git clone https://github.com/cdelamazaf/floreria-bot-.git
cd floreria-bot-
```

### 2. Instalar dependencias

```bash
pip install -r requirements.txt
```

### 3. Configurar variables de entorno

Crea un archivo `.env` o exporta las variables en la terminal:

```bash
export TELEGRAM_TOKEN="tu_token_de_telegram"
export GROQ_API_KEY="tu_key_de_groq"
export SHEET_ID="el_id_de_tu_google_sheet"
```

O en Windows:
```bash
set TELEGRAM_TOKEN=tu_token_de_telegram
set GROQ_API_KEY=tu_key_de_groq
set SHEET_ID=el_id_de_tu_google_sheet
```

### 4. Agregar credentials.json

Descarga el archivo de credenciales de Google Cloud (cuenta de servicio) y ponlo en la raíz del proyecto con el nombre `credentials.json`.

### 5. Configurar Google Sheets

Crea un Google Sheet con una pestaña llamada **Pedidos** y estos encabezados en la fila 1:

```
ID | Fecha registro | Cliente | Categoría | Descripción | Precio | Método pago | Fecha entrega | Estado
```

Comparte el sheet con el email de la cuenta de servicio (está en `credentials.json` en el campo `client_email`), dándole permisos de **Editor**.

### 6. Correr el bot

```bash
python bot.py
```

---

## Deploy en Railway

1. Sube el código a GitHub (sin el `credentials.json` si el repo es público)
2. Entra a [railway.app](https://railway.app) → New Project → Deploy from GitHub
3. Agrega las variables de entorno en la sección **Variables**:
   - `TELEGRAM_TOKEN`
   - `GROQ_API_KEY`
   - `SHEET_ID`
4. El bot corre solo 24/7

---

## APIs necesarias

| Servicio | Dónde obtener | Costo |
|---|---|---|
| Telegram Bot Token | [@BotFather](https://t.me/botfather) en Telegram | Gratis |
| Groq API Key | [console.groq.com](https://console.groq.com) | Gratis |
| Google Sheets API | [console.cloud.google.com](https://console.cloud.google.com) | Gratis |

---

## Valores por defecto

- **Precio:** $18.000
- **Método de pago:** transferencia
- **Fecha de entrega:** por definir
- **Estado inicial:** pendiente

---

## Métodos de pago reconocidos

Acepta cualquier forma natural: transferencia, Mach, Itaú, efectivo, o cualquier banco que se mencione.

---

## Migrar a Render (gratis para siempre)

Cuando se acaben los créditos de Railway:

1. Entra a [render.com](https://render.com) → New Web Service
2. Conecta el repo de GitHub
3. Build Command: `pip install -r requirements.txt`
4. Start Command: `python bot.py`
5. Agrega las variables de entorno
6. Deploy
