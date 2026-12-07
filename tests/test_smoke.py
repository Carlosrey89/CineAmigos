"""Pruebas de humo del flujo completo: cuentas, lista, amigos y recomendaciones."""
import io
import os
import tempfile
import unittest
from unittest.mock import patch

TMP = tempfile.mkdtemp(prefix="cineamigos-test-")
os.environ["CINEAMIGOS_DB"] = os.path.join(TMP, "test.db")

from app import app  # noqa: E402
from database import get_connection  # noqa: E402
from netflix_import import clean_title, collapse_series, normalize, parse_date  # noqa: E402

app.config.update(TESTING=True, WERKZEUG_TESTING=True)


class CineAmigosTest(unittest.TestCase):
    def setUp(self):
        conn = get_connection()
        for table in ("recommendations", "friendships", "entries", "titles", "users"):
            conn.execute(f"DELETE FROM {table}")
        conn.commit()
        conn.close()
        self.a = app.test_client()
        self.b = app.test_client()

    @staticmethod
    def register(client, username):
        return client.post("/registro", data={
            "username": username,
            "display_name": username.capitalize(),
            "password": "secreto123",
            "confirm": "secreto123",
        }, follow_redirects=True)

    def test_flujo_completo(self):
        self.assertEqual(self.register(self.a, "ana").status_code, 200)
        self.assertEqual(self.register(self.b, "bruno").status_code, 200)
        conn = get_connection()
        bruno_id = conn.execute(
            "SELECT id FROM users WHERE username = 'bruno'"
        ).fetchone()["id"]
        conn.close()

        # Añadir un título manualmente y puntuarlo.
        response = self.a.post("/titulo/nuevo", data={
            "title": "La gran aventura", "media_type": "movie", "year": "2020",
            "genres": "Aventura, Comedia", "status": "vista",
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)

        conn = get_connection()
        entry = conn.execute("SELECT id, title_id FROM entries LIMIT 1").fetchone()
        self.assertIsNotNone(entry)
        conn.close()

        self.a.post(f"/entradas/{entry['id']}", data={
            "status": "vista", "rating": "9", "watched_date": "2026-01-15",
            "review": "Me encantó", "rewatches": "1",
        })
        conn = get_connection()
        saved = conn.execute("SELECT * FROM entries WHERE id = ?", (entry["id"],)).fetchone()
        self.assertEqual(saved["rating"], 9)
        self.assertEqual(saved["review"], "Me encantó")
        self.assertEqual(saved["watched_date"], "2026-01-15")
        self.assertEqual(saved["rewatches"], 1)
        conn.close()

        # Actualización rápida no debe borrar la opinión ni la fecha.
        self.a.post(f"/entradas/{entry['id']}", data={"status": "viendo", "rating": "7"})
        conn = get_connection()
        quick = conn.execute("SELECT * FROM entries WHERE id = ?", (entry["id"],)).fetchone()
        self.assertEqual(quick["review"], "Me encantó")
        self.assertEqual(quick["watched_date"], "2026-01-15")
        conn.close()

        # Plataformas: una predefinida y otra personalizada.
        conn = get_connection()
        netflix_id = conn.execute("SELECT id FROM platforms WHERE name = 'Netflix'").fetchone()["id"]
        conn.close()
        self.a.post(f"/entradas/{entry['id']}/plataformas", data={
            "platforms": [str(netflix_id)], "custom_platform": "HBO Max",
        })
        filtered = self.a.get(f"/mi-lista?plataforma={netflix_id}").get_data(as_text=True)
        self.assertIn("La gran aventura", filtered)
        conn = get_connection()
        names = [r["name"] for r in conn.execute(
            "SELECT p.name FROM title_platforms tp JOIN platforms p ON p.id = tp.platform_id "
            "WHERE tp.title_id = ?", (entry["title_id"],)
        )]
        conn.close()
        self.assertIn("Netflix", names)
        self.assertIn("Max", names)

        # Amistad: ana la pide y bruno la acepta.
        self.a.post("/amigos", data={"username": "bruno"})
        conn = get_connection()
        request = conn.execute("SELECT id FROM friendships WHERE status = 'pending'").fetchone()
        conn.close()
        self.assertIsNotNone(request)
        self.b.post(f"/amigos/{request['id']}/aceptar")

        # Ana recomienda el título y Bruno lo añade a sus pendientes.
        self.a.post(f"/recomendar/{entry['title_id']}", data={
            "friend_id": bruno_id, "note": "Tienes que verla",
        })
        page = self.b.get("/recomendaciones")
        self.assertIn("La gran aventura", page.get_data(as_text=True))
        conn = get_connection()
        rec = conn.execute("SELECT id FROM recommendations LIMIT 1").fetchone()
        conn.close()
        self.b.post(f"/recomendaciones/{rec['id']}/añadir")

        conn = get_connection()
        bruno_entry = conn.execute(
            "SELECT status FROM entries WHERE user_id = ? AND title_id = ?",
            (bruno_id, entry["title_id"]),
        ).fetchone()
        conn.close()
        self.assertIsNotNone(bruno_entry)
        self.assertEqual(bruno_entry["status"], "pendiente")

        # Páginas principales responden.
        for path in ("/", "/mi-lista", "/estadisticas", "/amigos",
                     "/usuario/ana", "/usuario/bruno", "/titulo/nuevo"):
            self.assertEqual(self.a.get(path).status_code, 200, path)

    def test_registro_rechaza_usuario_invalido(self):
        response = self.register(self.a, "a!")
        self.assertIn("usuario debe tener", response.get_data(as_text=True))

    def test_importacion_sin_perfil_coincidente_importa_todo(self):
        self.register(self.a, "carlos")
        csv_data = (
            "Profile Name,Start Time,Title\n"
            "Ana,15/01/2026 22:00,Solo de Ana\n"
        ).encode("utf-8")
        response = self.a.post("/importar", data={
            "archivos": [(io.BytesIO(csv_data), "ana.csv")],
            "perfil": "Carlos",
            "status": "vista",
        }, content_type="multipart/form-data", follow_redirects=True)
        body = response.get_data(as_text=True)
        self.assertIn("No había filas del perfil", body)
        conn = get_connection()
        total = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        conn.close()
        self.assertEqual(total, 1)

    def test_reimportar_no_duplica_y_puede_actualizar_fecha(self):
        self.register(self.a, "carlos")

        def csv_con_fecha(fecha):
            return (
                "Profile Name,Start Time,Title\n"
                "Carlos,{},Pelicula Repetida\n".format(fecha)
            ).encode("utf-8")

        self.a.post("/importar", data={
            "archivos": [(io.BytesIO(csv_con_fecha("01/01/2026 20:00")), "viejo.csv")],
        }, content_type="multipart/form-data", follow_redirects=True)

        conn = get_connection()
        entry = conn.execute("SELECT id FROM entries").fetchone()
        conn.execute(
            "UPDATE entries SET rating = 9, review = 'Mi opinión personal' WHERE id = ?",
            (entry["id"],),
        )
        conn.commit()
        conn.close()

        response = self.a.post("/importar", data={
            "archivos": [(io.BytesIO(csv_con_fecha("01/02/2026 20:00")), "nuevo.csv")],
            "actualizar": "1",
        }, content_type="multipart/form-data", follow_redirects=True)
        body = response.get_data(as_text=True)
        self.assertIn("Fechas actualizadas", body)

        conn = get_connection()
        rows = conn.execute(
            "SELECT watched_date, rating, review FROM entries"
        ).fetchall()
        total = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        conn.close()
        self.assertEqual(total, 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["watched_date"], "2026-02-01")
        self.assertEqual(rows[0]["rating"], 9)
        self.assertEqual(rows[0]["review"], "Mi opinión personal")

    def test_agrupa_episodios_con_nombre_de_capitulo(self):
        self.register(self.a, "carlos")
        self.assertEqual(
            clean_title("Vikingos: Temporada 6: El profeta"), "Vikingos")
        self.assertEqual(
            clean_title("The Blacklist: Temporada 6: Dr. Hans Koehler (N.º 33)"),
            "The Blacklist")
        self.assertEqual(
            clean_title("La casa de papel: Parte 5: Vivir muchas vidas"),
            "La casa de papel")
        self.assertEqual(clean_title("Star Trek: Discovery"), "Star Trek: Discovery")

        csv_data = (
            "Profile Name,Start Time,Title,Season Number,Episode Number\n"
            "Carlos,15/01/2026 22:00,Vikingos: Temporada 6: El profeta,6,1\n"
            "Carlos,20/01/2026 22:00,Vikingos: Temporada 6: Fantasmas,6,2\n"
            "Carlos,21/01/2026 22:00,Vikingos: Temporada 6: La llave,6,3\n"
        ).encode("utf-8")
        self.a.post("/importar", data={
            "archivos": [(io.BytesIO(csv_data), "vikingos.csv")],
            "status": "vista",
        }, content_type="multipart/form-data", follow_redirects=True)
        conn = get_connection()
        rows = conn.execute(
            "SELECT t.title, e.review FROM entries e JOIN titles t ON t.id=e.title_id"
        ).fetchall()
        conn.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "Vikingos")
        self.assertIn("3 episodios", rows[0]["review"])

    @staticmethod
    def _grupos(*titulos):
        return [{
            "title": title,
            "key": normalize(title),
            "dates": [],
            "has_season": False,
            "episodes": 0,
            "profiles": [],
            "rows": 1,
        } for title in titulos]

    def test_clean_title_quita_miniserie_y_serie_numerada(self):
        self.assertEqual(
            clean_title("Caleidoscopio: Miniserie: Blanco (El golpe)"),
            "Caleidoscopio",
        )
        self.assertEqual(
            clean_title("The Witcher: El origen de la sangre: Miniserie: De magos, maldad y un caos monstruoso"),
            "The Witcher: El origen de la sangre",
        )
        self.assertEqual(
            clean_title("Top Boy: Summerhouse: Serie 1"),
            "Top Boy: Summerhouse",
        )
        self.assertEqual(clean_title("Star Trek: Discovery"), "Star Trek: Discovery")

    def test_collapse_series_agrupa_series_pero_no_sagas(self):
        # Star Trek: Discovery se agrupa por tres partes.
        resultado = collapse_series(self._grupos(
            "Star Trek: Discovery: Batalla en las estrellas binarias",
            "Star Trek: Discovery: El saludo vulcano",
        ))
        self.assertEqual(len(resultado), 1)
        self.assertEqual(resultado[0]["title"], "Star Trek: Discovery")
        self.assertEqual(resultado[0]["rows"], 2)

        # Hit & Run se agrupa por prefijo repetido (3 o más hermanos).
        resultado = collapse_series(self._grupos(
            "Hit & Run: Allanamiento de morada",
            "Hit & Run: Amigos y enemigos",
            "Hit & Run: Sangre de mi sangre",
        ))
        self.assertEqual(len(resultado), 1)
        self.assertEqual(resultado[0]["title"], "Hit & Run")
        self.assertEqual(resultado[0]["rows"], 3)

        # Dos películas de la misma saga no se juntan.
        resultado = collapse_series(self._grupos(
            "Spider-Man: Homecoming",
            "Spider-Man: Lejos de casa",
        ))
        self.assertEqual(len(resultado), 2)
        self.assertEqual(
            sorted(g["title"] for g in resultado),
            ["Spider-Man: Homecoming", "Spider-Man: Lejos de casa"],
        )

        # The Witcher y su precuela siguen siendo dos series distintas.
        resultado = collapse_series(self._grupos(
            "The Witcher: Temporada 1: Los lobos Blancos",
            "The Witcher: Temporada 1: Cuatro grandes",
            "The Witcher: El origen de la sangre: Miniserie: De magos, maldad y un caos monstruoso",
            "The Witcher: El origen de la sangre: Miniserie: De guerreros, velatorios y mundos asombrosos",
        ))
        self.assertEqual(len(resultado), 2)
        titulos = {g["title"]: g["rows"] for g in resultado}
        self.assertEqual(titulos["The Witcher"], 2)
        self.assertEqual(titulos["The Witcher: El origen de la sangre"], 2)

    def test_parse_fechas_de_netflix(self):
        self.assertEqual(parse_date("2024-05-14T22:15:00Z"), "2024-05-14")
        self.assertEqual(parse_date("15/01/2026 22:00:00"), "2026-01-15")
        self.assertEqual(parse_date("1/21/2026 20:00"), "2026-01-21")
        self.assertIsNone(parse_date(""))

    def test_importar_csv_de_netflix(self):
        self.register(self.a, "carlos")
        csv_one = (
            "Profile Name,Start Time,Duration,Title,Season Number,Episode Number,Episode Title\n"
            "Carlos,15/01/2026 22:00,45:00,The Bear,1,2,Review\n"
            "Carlos,20/01/2026 22:00,45:00,The Bear,1,3,Forks\n"
            "Carlos,21/01/2026 20:00,120:00,Interstellar,,,\n"
        ).encode("utf-8")
        csv_two = (
            "Perfil,Hora de inicio,Duración,Título,Temporada,Episodio\n"
            "Carlos,22/02/2026 19:00,50:00,The Bear,2,1\n"
            "Ana,23/02/2026 19:00,50:00,Otro show,1,1\n"
        ).encode("utf-8-sig")
        response = self.a.post("/importar", data={
            "archivos": [
                (io.BytesIO(csv_one), "activity1.csv"),
                (io.BytesIO(csv_two), "activity2.csv"),
            ],
            "perfil": "Carlos",
            "status": "vista",
        }, content_type="multipart/form-data", follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn("Importación completada", body)
        self.assertIn("Tu cuenta: Carlos", body)
        self.assertIn('id="import-result"', body)
        self.assertIn("2", body)  # títulos importados

        conn = get_connection()
        uid = conn.execute("SELECT id FROM users WHERE username = 'carlos'").fetchone()["id"]
        rows = conn.execute(
            """SELECT t.title, e.watched_date, e.review FROM entries e
               JOIN titles t ON t.id = e.title_id WHERE e.user_id = ?""", (uid,)
        ).fetchall()
        conn.close()
        self.assertEqual(len(rows), 2)
        by_title = {r["title"]: r for r in rows}
        self.assertEqual(by_title["The Bear"]["watched_date"], "2026-02-22")
        self.assertIn("3 episodios", by_title["The Bear"]["review"])
        self.assertEqual(by_title["Interstellar"]["watched_date"], "2026-01-21")

        # Una segunda importación no duplica títulos.
        self.a.post("/importar", data={
            "archivos": [(io.BytesIO(csv_one), "activity1.csv")],
            "status": "vista",
        }, content_type="multipart/form-data", follow_redirects=True)
        conn = get_connection()
        total = conn.execute(
            "SELECT COUNT(*) FROM entries WHERE user_id = ?", (uid,)
        ).fetchone()[0]
        conn.close()
        self.assertEqual(total, 2)

    def test_filtro_de_busqueda_por_tipo(self):
        self.register(self.a, "carlos")
        resultados = [
            {"source": "tmdb", "source_id": "1", "media_type": "movie",
             "title": "PeliculaUnica", "year": 2020, "overview": "", "genres": "Drama",
             "poster_url": "", "score": 7},
            {"source": "tmdb", "source_id": "2", "media_type": "tv",
             "title": "SerieUnica", "year": 2021, "overview": "", "genres": "Drama",
             "poster_url": "", "score": 8},
            {"source": "tmdb", "source_id": "3", "media_type": "movie",
             "title": "DocumentalUnico", "year": 2022, "overview": "",
             "genres": "Documental", "poster_url": "", "score": 9},
            {"source": "tmdb", "source_id": "4", "media_type": "tv",
             "title": "DocuTvUnica", "year": 2023, "overview": "",
             "genres": "Documental, Historia", "poster_url": "", "score": 6},
        ]
        with patch("app.search_catalog", return_value=resultados):
            todos = self.a.get("/buscar?q=prueba").get_data(as_text=True)
            pelis = self.a.get("/buscar?q=prueba&tipo=movie").get_data(as_text=True)
            series = self.a.get("/buscar?q=prueba&tipo=tv").get_data(as_text=True)
            documentales = self.a.get("/buscar?q=prueba&tipo=documental").get_data(as_text=True)

        for nombre in ("PeliculaUnica", "SerieUnica", "DocumentalUnico", "DocuTvUnica"):
            self.assertIn(nombre, todos)
        self.assertIn("PeliculaUnica", pelis)
        self.assertNotIn("SerieUnica", pelis)
        self.assertNotIn("DocumentalUnico", pelis)
        self.assertIn("SerieUnica", series)
        self.assertNotIn("DocuTvUnica", series)
        self.assertNotIn("PeliculaUnica", series)
        self.assertIn("DocumentalUnico", documentales)
        self.assertIn("DocuTvUnica", documentales)
        self.assertNotIn("PeliculaUnica", documentales)
        self.assertNotIn("SerieUnica", documentales)

    def test_busqueda_marca_los_titulos_que_ya_tengo(self):
        self.register(self.a, "carlos")
        with patch("app.sync_tmdb_platforms"):
            self.a.post("/entradas", data={
                "source": "tmdb", "source_id": "77", "media_type": "movie",
                "title": "Ya En Mi Lista", "year": "2020", "status": "vista",
            })
        self.a.post("/titulo/nuevo", data={
            "title": "Manual Propia", "year": "2019", "media_type": "movie",
        })
        resultados = [
            {"source": "tmdb", "source_id": "77", "media_type": "movie",
             "title": "Ya En Mi Lista", "year": 2020, "overview": "",
             "genres": "Drama", "poster_url": "", "score": 7},
            # Mismo título que una entrada manual (sin source_id): también cuenta.
            {"source": "tmdb", "source_id": "88", "media_type": "movie",
             "title": "Manual Propia", "year": 2019, "overview": "",
             "genres": "Drama", "poster_url": "", "score": 8},
            {"source": "tmdb", "source_id": "99", "media_type": "movie",
             "title": "Todavia No La Tengo", "year": 2021, "overview": "",
             "genres": "Drama", "poster_url": "", "score": 6},
        ]
        with patch("app.search_catalog", return_value=resultados):
            page = self.a.get("/buscar?q=prueba").get_data(as_text=True)

        self.assertEqual(page.count("✓ En tu lista"), 2)
        self.assertIn("Ver en Mi lista", page)
        # Solo el título que no está en la lista conserva el formulario de guardado.
        self.assertEqual(page.count('name="status"'), 1)

    def test_guardado_rapido_de_nota_y_estado(self):
        self.register(self.a, "carlos")
        self.a.post("/titulo/nuevo", data={
            "title": "Serie Rapida", "media_type": "tv", "status": "pendiente",
        }, follow_redirects=True)
        conn = get_connection()
        entry = conn.execute("SELECT id, status, rating, review FROM entries").fetchone()
        conn.close()

        response = self.a.post(f"/entradas/{entry['id']}/rapido", data={
            "status": "vista", "rating": "8",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"ok": True, "status": "vista", "rating": 8})

        conn = get_connection()
        saved = conn.execute("SELECT status, rating, review FROM entries WHERE id = ?",
                             (entry["id"],)).fetchone()
        conn.close()
        self.assertEqual(saved["status"], "vista")
        self.assertEqual(saved["rating"], 8)
        self.assertEqual(saved["review"], "")

        # Una nota fuera de rango se interpreta como "Sin nota".
        response = self.a.post(f"/entradas/{entry['id']}/rapido", data={"rating": "99"})
        self.assertIsNone(response.get_json()["rating"])

        # La lista sirve el formulario preparado para guardar sin recargar.
        html = self.a.get("/mi-lista").get_data(as_text=True)
        self.assertIn("data-quick-url=", html)
        self.assertIn("quick_save.js", html)

        # Otra cuenta no puede tocar la entrada.
        self.register(self.b, "bruno")
        self.assertEqual(
            self.b.post(f"/entradas/{entry['id']}/rapido", data={"rating": "1"}).status_code,
            404,
        )

    def test_ordenacion_de_mi_lista(self):
        self.register(self.a, "carlos")
        titulos = [("Peli Vieja", "2001"), ("Peli Nueva", "2024"), ("Peli Media", "2010")]
        for title, year in titulos:
            self.a.post("/titulo/nuevo", data={
                "title": title, "year": year, "media_type": "movie",
            }, follow_redirects=True)

        conn = get_connection()
        datos = {
            "Peli Vieja": ("2026-01-03 10:00:00", None),
            "Peli Nueva": ("2026-01-02 10:00:00", "2026-01-10"),
            "Peli Media": ("2026-01-01 10:00:00", "2026-01-05"),
        }
        for title, (created, watched) in datos.items():
            conn.execute(
                """UPDATE entries SET created_at = ?, watched_date = ?
                   WHERE title_id = (SELECT id FROM titles WHERE title = ?)""",
                (created, watched, title),
            )
        conn.commit()
        conn.close()

        def orden(orden):
            html = self.a.get("/mi-lista?orden=" + orden).get_data(as_text=True)
            return [t for t in sorted(datos, key=lambda name: html.index(name))]

        self.assertEqual(orden("anio"), ["Peli Nueva", "Peli Media", "Peli Vieja"])
        self.assertEqual(orden("recientes"), ["Peli Vieja", "Peli Nueva", "Peli Media"])
        self.assertEqual(orden("vistos"), ["Peli Nueva", "Peli Media", "Peli Vieja"])
        self.assertEqual(orden("titulo"), ["Peli Media", "Peli Nueva", "Peli Vieja"])

    def test_descubrir_muestra_tendencias_y_top_solo_amigos(self):
        self.register(self.a, "ana")
        self.register(self.b, "bruno")
        c = app.test_client()
        self.register(c, "carla")
        conn = get_connection()
        ana = conn.execute("SELECT id FROM users WHERE username='ana'").fetchone()["id"]
        bruno = conn.execute("SELECT id FROM users WHERE username='bruno'").fetchone()["id"]
        carla = conn.execute("SELECT id FROM users WHERE username='carla'").fetchone()["id"]
        # Solo bruno es amigo aceptado de ana.
        conn.execute("INSERT INTO friendships(user_id, friend_id, status) VALUES (?,?, 'accepted')",
                     (ana, bruno))
        conn.execute("""INSERT INTO titles(source,source_id,media_type,title,year)
                        VALUES ('tmdb','99','movie','Top Amigos',2024)""")
        title_id = conn.execute("SELECT id FROM titles WHERE source_id='99'").fetchone()["id"]
        conn.execute("INSERT INTO entries(user_id,title_id,status,rating) VALUES (?,?, 'vista', 9)",
                     (bruno, title_id))
        conn.execute("INSERT INTO entries(user_id,title_id,status,rating) VALUES (?,?, 'vista', 10)",
                     (carla, title_id))  # no amiga: no debe contar
        conn.commit()
        conn.close()

        fake = [{"source": "tmdb", "source_id": "1", "media_type": "movie",
                 "title": "Trend Movie", "year": 2025, "overview": "",
                 "genres": "Drama", "poster_url": "", "score": 8.2}]
        with patch("app.discover_catalog", return_value=fake) as mock_discover:
            page = self.a.get("/descubrir?tipo=movie&genero=drama").get_data(as_text=True)
        mock_discover.assert_called_once_with("movie", "drama")
        self.assertIn("Trend Movie", page)
        self.assertNotIn("Top Amigos", page)

        # Al aceptar también a carla, ya hay 2 votos de amigos aceptados.
        conn = get_connection()
        conn.execute("INSERT INTO friendships(user_id, friend_id, status) VALUES (?,?, 'accepted')",
                     (ana, carla))
        conn.commit()
        conn.close()
        with patch("app.discover_catalog", return_value=fake):
            page = self.a.get("/descubrir").get_data(as_text=True)
        self.assertIn("Top Amigos", page)

    def test_descubrir_oculta_los_titulos_ya_vistos(self):
        self.register(self.a, "carlos")
        conn = get_connection()
        uid = conn.execute("SELECT id FROM users WHERE username='carlos'").fetchone()["id"]
        for source_id, title, status in (
            ("501", "Ya Vista", "vista"),
            ("502", "Pendiente Vista", "pendiente"),
            ("504", "Abandonada Tambien", "abandonada"),
        ):
            conn.execute(
                """INSERT INTO titles(source, source_id, media_type, title, year)
                   VALUES ('tmdb', ?, 'movie', ?, 2024)""",
                (source_id, title),
            )
            title_id = conn.execute("SELECT id FROM titles WHERE source_id = ?", (source_id,)).fetchone()["id"]
            conn.execute(
                "INSERT INTO entries(user_id, title_id, status) VALUES (?, ?, ?)",
                (uid, title_id, status),
            )
        conn.commit()
        conn.close()

        fake = [
            {"source": "tmdb", "source_id": "501", "media_type": "movie",
             "title": "Ya Vista", "year": 2024, "overview": "",
             "genres": "Drama", "poster_url": "", "score": 8},
            {"source": "tmdb", "source_id": "502", "media_type": "movie",
             "title": "Pendiente Vista", "year": 2024, "overview": "",
             "genres": "Drama", "poster_url": "", "score": 7},
            {"source": "tmdb", "source_id": "503", "media_type": "movie",
             "title": "Nueva Para Descubrir", "year": 2025, "overview": "",
             "genres": "Drama", "poster_url": "", "score": 6},
            {"source": "tmdb", "source_id": "504", "media_type": "movie",
             "title": "Abandonada Tambien", "year": 2024, "overview": "",
             "genres": "Drama", "poster_url": "", "score": 5},
        ]
        with patch("app.discover_catalog", return_value=fake):
            page = self.a.get("/descubrir").get_data(as_text=True)

        self.assertNotIn("Ya Vista", page)
        self.assertNotIn("Abandonada Tambien", page)
        self.assertIn("Pendiente Vista", page)
        self.assertIn("✓ Ya está en tu lista · Pendiente", page)
        self.assertIn("Nueva Para Descubrir", page)

    def test_visitante_ve_landing(self):
        response = app.test_client().get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("CineAmigos", response.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
