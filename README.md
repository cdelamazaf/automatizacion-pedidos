# 📦 Automatización de Pedidos

Bot de Telegram con IA para gestionar pedidos de un negocio de figuritas y manualidades a pedido. Interpreta mensajes de **texto y notas de voz** en lenguaje natural, registra y actualiza pedidos en **Google Sheets**, ofrece **botones rápidos** y responde consultas sobre el negocio.

---

## ¿Qué puede hacer?

Puedes escribirle o mandarle una **nota de voz** al bot en Telegram como si fuera un mensaje normal y el bot entiende y actúa:

| Mensaje (texto o nota de voz) | Acción |
|---|---|
| "la señora Ana pidió una figurita del Colegio San Benito" | Registra el pedido con precio estándar ($18.000) |
| "María pidió 2 de Frozen para el 20/11, paga por Mach" | Registra con cantidad, fecha y método de pago Mach |
| "el pedido de Ana está listo" | Cambia el estado en el sheet |
| "cambia el precio de Ana a 15000" | Corrige el pedido |
| "elimina el pedido de Pedro" | Borra el pedido del sheet |
| "cuántos pedidos de Frozen tengo" | Consulta por categoría |
| "cuál es el próximo pedido" | Muestra el más cercano por fecha |
| "qué tengo para la próxima semana" | Lista pedidos de los próximos 7 días |
| "cuánto me deben" | Muestra pedidos por cobrar y el total |
| "cambia a hoja 2" / "usa la hoja Pedidos" | Cambia la pestaña activa del Google Sheet |

### Menú fijo y botones rápidos
- **`/start` o `/menu`** muestra un menú fijo en la parte inferior con 4 accesos directos:
  - `📅 Esta semana` — entregas de los próximos 7 días
  - `📋 Pendientes` — pedidos activos paginados de a 6
  - `💰 Por cobrar` — pedidos pendientes con el total acumulado
  - `📊 Abrir Excel` — botón directo a la pestaña activa de Google Sheets
- Cada pedido registrado y cada lista incluyen botones táctiles para marcar **`🔧 En proceso`**, **`✅ Listo`**, **`📦 Entregado`**, **`🗑 Borrar`** (con confirmación) y navegar páginas (**`⬅️ Anterior`** / **`Siguiente ➡️`**).

---

## Stack

- **Python** — lenguaje principal
- **python-telegram-bot** — conexión con Telegram (texto, audios, comandos y botones)
- **Groq (`openai/gpt-oss-20b`)** — IA para interpretar mensajes en lenguaje natural
- **Groq Whisper (`whisper-large-v3-turbo`)** — transcripción de notas de voz y audios en español
- **gspread** — lectura y escritura en Google Sheets
- **Railway** — hosting del bot 24/7

---

## Estructura del proyecto

```
automatizacion-pedidos/
├── bot.py              # Código principal del bot
├── requirements.txt    # Dependencias Python
├── railway.json        # Configuración de despliegue en Railway
├── .gitignore          # Archivos excluidos de Git
└── README.md
```

---

## Setup local

### 1. Clonar el repo

```bash
git clone https://github.com/cdelamazaf/automatizacion-pedidos.git
cd automatizacion-pedidos
```

### 2. Instalar dependencias

```bash
pip install -r requirements.txt
```

### 3. Configurar variables de entorno

Obligatorias:

```bash
export TELEGRAM_TOKEN="tu_token_de_telegram"
export GROQ_API_KEY="tu_key_de_groq"
export SHEET_ID="el_id_de_tu_google_sheet"
```

Opcionales (para cambiar los modelos de Groq sin editar código):

```bash
export GROQ_MODEL="openai/gpt-oss-20b"
export GROQ_WHISPER_MODEL="whisper-large-v3-turbo"
```

En Windows (PowerShell):

```powershell
$env:TELEGRAM_TOKEN="tu_token_de_telegram"
$env:GROQ_API_KEY="tu_key_de_groq"
$env:SHEET_ID="el_id_de_tu_google_sheet"
```

### 4. Credenciales de Google

El bot se conecta a Google Sheets con una **cuenta de servicio**:

1. En [Google Cloud Console](https://console.cloud.google.com) crea un proyecto y activa la **Google Sheets API**.
2. Ve a **IAM y administración → Cuentas de servicio**, crea una cuenta y en la pestaña **Claves** elige **Agregar clave → Crear clave nueva → JSON**.

El bot busca las credenciales en este orden:

- **Variable `GOOGLE_CREDENTIALS`** con el contenido del JSON (tal cual o en base64). Es la forma recomendada para Railway u otro hosting.
- **Archivo `credentials.json`** en la raíz del proyecto. Cómodo para correrlo en local; ya está en `.gitignore`.

> ⚠️ Nunca subas `credentials.json` a GitHub. Si se te escapa, borra esa clave en Google Cloud y crea una nueva.

Para pasar el JSON a base64 (una sola línea, fácil de pegar):

```powershell
[Convert]::ToBase64String([IO.File]::ReadAllBytes("credentials.json")) | Set-Clipboard
```

### 5. Configurar Google Sheets

Crea un Google Sheet con una pestaña llamada **Pedidos** y estos encabezados en la fila 1:

```
ID | Fecha registro | Cliente | Categoría | Descripción | Precio | Método pago | Fecha entrega | Estado
```

Comparte el sheet con el email de la cuenta de servicio (campo `client_email` de `credentials.json`) dándole permisos de **Editor**.

### 6. Correr el bot

```bash
python bot.py
```

---

## Deploy en Railway

1. Sube el código a GitHub (sin `credentials.json`).
2. Entra a [railway.app](https://railway.app) → **New Project** → **Deploy from GitHub** y selecciona `automatizacion-pedidos`.
3. Agrega las variables de entorno en la sección **Variables**:
   - `TELEGRAM_TOKEN`
   - `GROQ_API_KEY`
   - `SHEET_ID`
   - `GOOGLE_CREDENTIALS` — el contenido de tu JSON de cuenta de servicio (ver paso 4 del setup)
   - *(Opcionales)* `GROQ_MODEL`, `GROQ_WHISPER_MODEL`
4. Railway instala `requirements.txt` y ejecuta `python bot.py` automáticamente 24/7.

---

## APIs necesarias

| Servicio | Dónde obtener | Costo |
|---|---|---|
| Telegram Bot Token | [@BotFather](https://t.me/botfather) en Telegram | Gratis |
| Groq API Key | [console.groq.com](https://console.groq.com) | Gratis |
| Google Sheets API | [console.cloud.google.com](https://console.cloud.google.com) | Gratis |

---

## Valores por defecto

- **Precio unitario:** $18.000
- **Método de pago:** transferencia
- **Fecha de entrega:** por definir
- **Estado inicial:** pendiente

---

## Métodos de pago reconocidos

Acepta cualquier forma natural: transferencia, Mach, Itaú, BancoEstado, efectivo, o cualquier banco que se mencione.

---

## Alternativa de hosting: Render

1. Entra a [render.com](https://render.com) → **New Background Worker** (o Web Service)
2. Conecta el repo `automatizacion-pedidos`
3. Build Command: `pip install -r requirements.txt`
4. Start Command: `python bot.py`
5. Agrega las mismas variables de entorno (incluida `GOOGLE_CREDENTIALS`) y despliega
