# 🎬 CineAmigos

App web para apuntar, puntuar y recomendar películas y series con tus amigos.
Hecha con Python + Flask + SQLite: no necesitas instalar bases de datos ni servidores extra.

## Qué incluye

- **Cuentas y perfiles** con contraseña y perfil público compartible (`/usuario/tu_usuario`).
- **Búsqueda de títulos**: escribes el nombre y aparece con póster, año, géneros y sinopsis.
  - Con clave de TMDB: datos completos de películas **y** series.
  - Sin clave: usa Wikipedia como respaldo para funcionar desde el primer momento.
  - También puedes añadir títulos a mano.
- **Lista personal** con cuatro estados: pendiente, viendo, vista y abandonada.
- **Importar Netflix**: sube varios CSV desde **Importar**; los episodios se agrupan en un título por serie (incluso cuando Netflix escribe `Serie: Temporada 3: Capítulo 5`), se guarda la última fecha de visionado y se enriquece con TMDB. Durante la subida se muestra una barra de progreso y el estado de cada fase. Volver a subir un CSV **no crea duplicados**: omite lo ya importado y, si quieres, solo refresca la fecha sin tocar tu nota ni tu puntuación.
- **Dónde verlo**: marca en qué plataformas está cada título (Netflix, Prime Video, Disney+, Max…), añade otras a mano y filtra tu lista por plataforma. Con clave de TMDB se rellenan automáticamente para España.
- **Notas del 1 al 10**, fecha en que lo viste, opinión personal y re-visualizaciones. En **Mi lista**, cambiar el estado o la nota se guarda al instante, sin pulsar «Guardar».
- **Filtros, búsqueda y ordenación** de tu lista: añadidos recientemente, vistos recientemente, última actividad, mejor valorados, por título o por año de estreno. En **Buscar** puedes filtrar los resultados por **películas, series o documentales** (las tres opciones son excluyentes).
- **Amistades** por solicitud (si los dos se añaden, se acepta automáticamente).
- **Recomendaciones** entre amigos con mensaje; el receptor puede añadirlas a sus pendientes con un clic.
- **Actividad de amigos** en el inicio y **estadísticas** (nota media, géneros favoritos, distribución de notas).
- Diseño responsive: se ve bien en móvil.

## Puesta en marcha

Necesitas Python 3.10 o superior.

```powershell
cd cineamigos
python -m pip install -r requirements.txt
python app.py
```

Abre <http://127.0.0.1:5000>, crea tu cuenta y empieza. En Windows también puedes hacer doble clic en `run.bat`.

## Verla en el móvil (misma Wi‑Fi)

El diseño ya es responsive, así que la app se ve bien en el teléfono. Para abrirla desde el móvil sin PC delante todo el rato:

1. En el PC, ejecuta `run_movil.bat` (o en PowerShell: `$env:CINEAMIGOS_HOST='0.0.0.0'; python app.py`).
2. Mira la dirección que muestra al arrancar, por ejemplo `http://192.168.1.23:5000`.
3. En el móvil, conectado a la **misma Wi‑Fi** que el PC, abre esa dirección en el navegador.
4. Opcional: en Chrome/Safari usa «Añadir a pantalla de inicio» para abrirla como una app.

Notas:
- El PC debe estar encendido y con CineAmigos ejecutándose.
- Si no carga, permite Python en el firewall de Windows para redes privadas.
- No uses esto como servidor público; está pensado para tu red local.

## Usarla sin PC (hosting en internet)

Para entrar desde el móvil en cualquier sitio, la app tiene que vivir en un servidor. Ya he dejado preparados `Procfile`, `render.yaml` y `gunicorn` para desplegarla. **Importante:** en un plan gratis que no tenga disco la base SQLite se borra en cada despliegue/reinicio; usa un plan con disco persistente o acepta que es una demo.

### Opción recomendada: Render (con disco persistente)

1. Sube la carpeta `cineamigos/` a un repositorio privado en GitHub (no subas `cineamigos.db`, `.secret_key` ni `tmdb_api_key.txt`; ya están en `.gitignore`).
2. En [render.com](https://render.com) crea un **Web Service** desde ese repo. Si usas Blueprint, cogerá `render.yaml`.
3. Variables de entorno: `CINEAMIGOS_SECRET` (valor largo y aleatorio) y `TMDB_API_KEY` (tu clave v3). `CINEAMIGOS_DB` ya apunta a `/var/data/cineamigos.db`.
4. Activa un **disco** montado en `/var/data` (1 GB basta). Sin disco perderás la lista al reiniciar.
5. Despliega. La URL será algo como `https://cineamigos-xxxx.onrender.com`; ábrela desde el móvil y usa “Añadir a pantalla de inicio”.

### Subir tus datos actuales

Tu base real está en `cineamigos/cineamigos.db`. Para no empezar de cero, cópiala al disco del servicio (por Shell/SSH de Render o con el mecanismo de disco que ofrezca el plan) con el nombre `/var/data/cineamigos.db` y reinicia el servicio. Hazlo **antes** de usar la app en producción para no pisar datos nuevos.

### Seguridad mínima (ya contemplada)

- Las contraseñas se guardan con hash (`werkzeug`), no en texto plano.
- `CINEAMIGOS_SECRET` debe ser una clave larga y privada (en Render se genera sola con el blueprint).
- No subas `cineamigos.db` ni tu clave TMDB al repositorio.
- La app es personal: si la abres a más gente, añade HTTPS (lo da el hosting) y considera desactivar el registro público.

### Mejorar los resultados con TMDB (opcional pero recomendado)

1. Crea una cuenta gratis en [TMDB](https://www.themoviedb.org/).
2. Pide una clave API en **Ajustes → API** (`https://www.themoviedb.org/settings/api`).
3. Copia `tmdb_api_key.txt.example` a `tmdb_api_key.txt` y pega dentro solo la clave.
   También puedes usar la variable de entorno `TMDB_API_KEY`.

Sin clave la app busca en Wikipedia, así que **funciona igual desde el primer día**; la clave solo mejora posters, géneros, plataformas y separación entre películas y series.

Importante: copia la **API Key (v3 auth)**, que es una cadena de 32 caracteres. No sirve el **API Read Access Token (v4)**, que es mucho más largo. La app muestra el aviso de atribución exigido por TMDB en el pie de página.

## Uso rápido

1. Regístrate con un usuario (el que le darás a tus amigos).
2. **Importar** → sube uno o varios CSV de Netflix. Todo se guarda en tu cuenta; solo si el CSV mezcla varios perfiles de Netflix abre «Opciones avanzadas» para elegir el tuyo. Mantén marcado «Buscar cada título en TMDB».
3. **Buscar** → escribe un título → elige el filtro (Todo, Películas, Series o Documentales) → elige el estado → **Guardar**.
4. Abre el título para poner nota, fecha y tu opinión.
5. **Amigos** → añade a tus amigos por su usuario; ellos aceptan la solicitud.
6. Desde un título, **Recomendar** → elige amigo → escribe por qué.
7. Comparte tu perfil: `http://127.0.0.1:5000/usuario/tu_usuario`.

Para que tus amigos entren desde otros equipos, arranca con:

```powershell
$env:CINEAMIGOS_HOST="0.0.0.0"; python app.py
```

y abre `http://IP_DE_TU_EQUIPO:5000` desde su red local (recuerda permitir el puerto 5000 en el firewall).
Para un acceso desde internet, despliega en Render/Fly.io o similar (SQLite funciona bien para uso personal).

## Estructura

```
cineamigos/
├─ app.py                 rutas y lógica
├─ database.py            esquema SQLite
├─ catalog.py             búsqueda TMDB / Wikipedia
├─ netflix_import.py      lectura y agrupación de CSV de Netflix
├─ templates/             páginas (Jinja2)
├─ static/style.css       diseño
├─ tests/test_smoke.py    pruebas automáticas
├─ cineamigos.db          tu base de datos (se crea sola)
└─ .secret_key            clave de sesión (se crea sola)
```

## Pruebas

```powershell
python -m unittest discover -s tests -v
```

## Datos y privacidad

Todo se guarda en `cineamigos.db`, en esta misma carpeta. Haz una copia de ese archivo si no quieres perder tu lista. Las contraseñas se guardan con hash (Werkzeug), nunca en texto plano.

## Posibles mejoras siguientes

- Importar historial desde Trakt/Letterboxd/IMDb.
- Notificaciones al recibir recomendaciones.
- Listas conjuntas ("maratón de verano") y comparación de gustos.
- Instalable como PWA y sincronización entre dispositivos.
