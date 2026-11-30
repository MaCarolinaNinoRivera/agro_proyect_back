
import json
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait

URL = "https://atencionciudadano.ideam.gov.co/"
OUT = Path("output/diagnostico_dhime")
OUT.mkdir(parents=True, exist_ok=True)

options = Options()
options.add_argument("--start-maximized")
options.set_capability(
    "goog:loggingPrefs",
    {"performance": "ALL", "browser": "ALL"}
)

driver = webdriver.Chrome(options=options)
wait = WebDriverWait(driver, 45)


def guardar_json(nombre, datos):
    ruta = OUT / nombre
    ruta.write_text(
        json.dumps(datos, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Archivo guardado: {ruta}")


def estado_combo(combo_id):
    return driver.execute_script("""
        const id = arguments[0];
        const el = document.getElementById(id);

        if (!el) {
            return {id, encontrado: false};
        }

        const opciones = Array.from(el.options || []).map(o => ({
            texto: o.textContent.trim(),
            valor: o.value,
            seleccionado: o.selected
        }));

        let widget = null;
        try {
            if (window.jQuery && window.jQuery.fn &&
                window.jQuery.fn.data) {
                widget = window.jQuery(el).data("kendoDropDownList")
                      || window.jQuery(el).data("kendoComboBox")
                      || null;
            }
        } catch (e) {}

        return {
            id,
            encontrado: true,
            valor: el.value,
            deshabilitado: el.disabled,
            opciones: opciones,
            cantidadOpciones: opciones.length,
            kendo: !!widget,
            valorWidget: widget
                ? widget.value()
                : null,
            cantidadWidget: widget
                ? widget.dataSource.total()
                : null
        };
    """, combo_id)


try:
    print("Abriendo DHIME...")
    driver.get(URL)

    wait.until(
        lambda d: d.execute_script(
            "return document.readyState"
        ) == "complete"
    )

    input(
        "Espera a que cargue el mapa y pulsa Enter aquí..."
    )

    input(
        "Selecciona la pestaña Consultar y pulsa Enter..."
    )

    wait.until(
        lambda d: d.find_elements(
            "css selector", "#Parametro"
        )
    )

    # Registrar el estado inicial.
    ids = ["Parametro", "deptos", "municipio",
           "Codigo", "Estacion"]

    inicial = {
        combo_id: estado_combo(combo_id)
        for combo_id in ids
    }
    guardar_json("carga_inicial.json", inicial)

    # Seleccionar Precipitación usando la API de Kendo.
    seleccion = driver.execute_script("""
        const el = document.getElementById("Parametro");

        if (!el) {
            return {ok: false, error: "No existe #Parametro"};
        }

        const $ = window.jQuery;
        if (!$) {
            return {ok: false, error: "jQuery no disponible"};
        }

        const widget = $(el).data("kendoDropDownList")
                    || $(el).data("kendoComboBox");

        if (widget) {
            const opcion = widget.dataSource.data().find(
                x => String(x.value) === "PRECIPITACION"
            );

            if (!opcion) {
                return {
                    ok: false,
                    error: "Precipitación no está en el origen Kendo"
                };
            }

            widget.value("PRECIPITACION");
            widget.trigger("change");

            return {
                ok: true,
                metodo: "kendo",
                valor: widget.value(),
                texto: widget.text()
            };
        }

        return {
            ok: false,
            error: "No se encontró el widget Kendo"
        };
    """)

    print("\n--- SELECCIÓN ---")
    print(json.dumps(seleccion, ensure_ascii=False, indent=2))

    time.sleep(5)

    tras_variable = {
        combo_id: estado_combo(combo_id)
        for combo_id in ids
    }
    guardar_json("carga_tras_variable.json", tras_variable)

    # Revisar el combo de Departamento sin elegir una opción.
    apertura = driver.execute_script("""
        const el = document.getElementById("deptos");
        if (!el) {
            return {ok: false, error: "No existe #deptos"};
        }

        const $ = window.jQuery;
        const widget = $ &&
            ($(el).data("kendoDropDownList")
             || $(el).data("kendoComboBox"));

        if (!widget) {
            return {
                ok: false,
                error: "No se encontró el widget Kendo de Departamento"
            };
        }

        widget.open();

        return {
            ok: true,
            valor: widget.value(),
            texto: widget.text(),
            opciones: widget.dataSource.data().map(x => ({
                texto: x.text,
                valor: x.value
            }))
        };
    """)

    print("\n--- APERTURA DE DEPARTAMENTO ---")
    print(json.dumps(apertura, ensure_ascii=False, indent=2))

    time.sleep(5)

    tras_apertura = {
        combo_id: estado_combo(combo_id)
        for combo_id in ids
    }
    guardar_json(
        "carga_tras_abrir_departamento.json",
        tras_apertura
    )

    # Capturar las respuestas JSON reales del servidor.
    registros = []
    cuerpos = []

    try:
        for entrada in driver.get_log("performance"):
            mensaje = json.loads(entrada["message"])["message"]
            metodo = mensaje.get("method", "")
            params = mensaje.get("params", {})

            if metodo == "Network.responseReceived":
                respuesta = params.get("response", {})
                url = respuesta.get("url", "")
                mime = respuesta.get("mimeType", "")

                if (
                    "dhime.ideam.gov.co/server/rest/services/CNE/"
                    in url
                    or "modulopersonalizado.ideam.gov.co/" in url
                ):
                    registros.append({
                        "requestId": params.get("requestId"),
                        "url": url,
                        "estado": respuesta.get("status"),
                        "mimeType": mime
                    })

        # Recuperar el cuerpo de cada respuesta registrada.
        for registro in registros:
            request_id = registro.get("requestId")
            if not request_id:
                continue

            try:
                resultado = driver.execute_cdp_cmd(
                    "Network.getResponseBody",
                    {"requestId": request_id}
                )

                cuerpo = resultado.get("body", "")
                if resultado.get("base64Encoded"):
                    import base64
                    cuerpo = base64.b64decode(cuerpo).decode(
                        "utf-8", errors="replace"
                    )

                try:
                    contenido = json.loads(cuerpo)
                except (ValueError, TypeError):
                    contenido = cuerpo[:3000]

                # Guardar un resumen, evitando archivos enormes.
                if isinstance(contenido, dict):
                    resumen = {
                        "claves": list(contenido.keys()),
                        "error": contenido.get("error"),
                        "cantidadFeatures": len(
                            contenido.get("features", [])
                        ),
                        "cantidadResultados": len(
                            contenido.get("results", [])
                        ),
                        "cantidadVariables": len(
                            contenido.get("data", [])
                        ) if isinstance(
                            contenido.get("data"), list
                        ) else None,
                        "muestra": contenido.get(
                            "features", []
                        )[:2],
                        "contenido": contenido
                    }
                else:
                    resumen = {"contenido": contenido}

                cuerpos.append({
                    "url": registro["url"],
                    "estado": registro["estado"],
                    "respuesta": resumen
                })

            except Exception as exc:
                cuerpos.append({
                    "url": registro["url"],
                    "estado": registro["estado"],
                    "errorCaptura": str(exc)
                })

        guardar_json("respuestas_json_dhime.json", cuerpos)

    except Exception as exc:
        print("Error al recuperar respuestas:", repr(exc))

    # Guardar mensajes de consola del navegador.
    try:
        consola = driver.get_log("browser")
        guardar_json("consola_investigacion.json", consola)
    except Exception as exc:
        print("No se pudo leer la consola:", repr(exc))

    print("\n--- RESUMEN DE COMBOS ---")
    for combo_id in ids:
        print(
            combo_id,
            json.dumps(
                estado_combo(combo_id),
                ensure_ascii=False
            )
        )

    print("\nInvestigación terminada.")
    input("Pulsa Enter para cerrar Chrome...")

finally:
    driver.quit()
