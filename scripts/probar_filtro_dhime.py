
import json
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait

URL = "https://atencionciudadano.ideam.gov.co/"
OUT = Path("output/diagnostico_dhime")
OUT.mkdir(parents=True, exist_ok=True)

TIPOS_PRECIPITACION = {
    "Diario": {
        "id": "radio54",
        "texto": "Día pluviométrico (convencional)",
    },
    "Mensual": {
        "id": "radio82",
        "texto": "Precipitación total mensual",
    },
    "Anual": {
        "id": "radio116",
        "texto": "Precipitación total anual",
    },
}

options = Options()
options.add_argument("--start-maximized")

options.set_capability(
    "goog:loggingPrefs",
    {"performance": "ALL", "browser": "ALL"},
)

driver = webdriver.Chrome(options=options)
wait = WebDriverWait(driver, 60)


def guardar(nombre, datos):
    ruta = OUT / nombre
    ruta.write_text(
        json.dumps(datos, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Diagnóstico guardado: {ruta.resolve()}")


def inspeccionar():
    return driver.execute_script("""
        const ids = [
            "Parametro",
            "deptos",
            "municipio",
            "Codigo",
            "Estacion",
            "deptos2",
            "municipio2",
            "nombreEstacion",
            "deptos3"
        ];

        return ids.map(id => {
            const el = document.getElementById(id);

            if (!el) {
                return {
                    id,
                    encontrado: false
                };
            }

            const $ = window.jQuery;
            const widget = $ && (
                $(el).data("kendoDropDownList") ||
                $(el).data("kendoComboBox")
            );

            return {
                id,
                encontrado: true,
                valor: el.value,
                deshabilitado: el.disabled,
                kendo: !!widget,
                valorWidget: widget ? widget.value() : null,
                cantidadDatos: widget
                    ? widget.dataSource.data().length
                    : (el.options || []).length,
                opciones: widget
                    ? widget.dataSource.data().map(x => ({
                        texto: x.text,
                        valor: x.value
                    }))
                    : Array.from(el.options || []).map(o => ({
                        texto: o.textContent.trim(),
                        valor: o.value
                    }))
            };
        });
    """)


def seleccionar_precipitacion():
    return driver.execute_script("""
        const el = document.getElementById("Parametro");

        if (!el) {
            return {
                ok: false,
                error: "No existe el selector Parametro"
            };
        }

        const $ = window.jQuery;
        const widget = $ && (
            $(el).data("kendoDropDownList") ||
            $(el).data("kendoComboBox")
        );

        const opcion = Array.from(el.options || []).find(
            o => o.value === "PRECIPITACION"
        );

        if (!opcion) {
            return {
                ok: false,
                error: "No aparece PRECIPITACION"
            };
        }

        if (widget) {
            widget.value("PRECIPITACION");
            widget.trigger("change");
        } else {
            el.value = "PRECIPITACION";
            el.dispatchEvent(
                new Event("change", {bubbles: true})
            );
        }

        return {
            ok: true,
            valor: el.value,
            texto: opcion.textContent.trim()
        };
    """)


def seleccionar_tipo(nombre):
    tipo = TIPOS_PRECIPITACION[nombre]

    resultado = driver.execute_script("""
        const id = arguments[0];
        const radio = document.getElementById(id);

        if (!radio) {
            return {
                ok: false,
                error: "No se encontró el botón " + id
            };
        }

        const antes = radio.checked;

        // Ejecutar el evento real de la página DHIME.
        radio.click();

        return {
            ok: true,
            id: radio.id,
            seleccionado: radio.checked,
            antes: antes,
            texto: radio.closest("tr")
                ?.querySelector("td[title]")
                ?.textContent.trim() || "",
            onclick: radio.getAttribute("onclick")
        };
    """, tipo["id"])

    resultado["frecuencia"] = nombre
    resultado["texto_esperado"] = tipo["texto"]

    return resultado


try:
    print("Abriendo DHIME...")
    driver.get(URL)

    wait.until(
        lambda d: d.execute_script(
            "return document.readyState"
        ) == "complete"
    )

    input(
        "Espera a que cargue DHIME y pulsa Enter aquí..."
    )
    input(
        "Abre la pestaña Consultar y pulsa Enter aquí..."
    )

    wait.until(
        lambda d: d.find_elements("id", "Parametro")
    )

    inicial = inspeccionar()
    print("\\n--- ESTADO INICIAL ---")
    print(json.dumps(inicial, ensure_ascii=False, indent=2))
    guardar("diagnostico_inicial.json", inicial)

    seleccion = seleccionar_precipitacion()
    print("\\n--- SELECCIÓN DE PRECIPITACIÓN ---")
    print(json.dumps(seleccion, ensure_ascii=False, indent=2))

    if not seleccion.get("ok"):
        raise RuntimeError(
            "No se pudo seleccionar la variable Precipitación"
        )

    time.sleep(3)

    estado_tipos = driver.execute_script("""
        return ["radio54", "radio82", "radio116"].map(id => {
            const el = document.getElementById(id);

            return el ? {
                id: el.id,
                existe: true,
                seleccionado: el.checked,
                onclick: el.getAttribute("onclick"),
                texto: el.closest("tr")
                    ?.querySelector("td[title]")
                    ?.textContent.trim() || ""
            } : {
                id,
                existe: false
            };
        });
    """)

    print("\\n--- BOTONES DE PRECIPITACIÓN ---")
    print(json.dumps(
        estado_tipos,
        ensure_ascii=False,
        indent=2
    ))
    guardar("botones_precipitacion.json", estado_tipos)

    for nombre in TIPOS_PRECIPITACION:
        input(
            f"\\nCuando quieras probar {nombre}, "
            "pulsa Enter en la terminal..."
        )

        resultado = seleccionar_tipo(nombre)

        print(f"\\n--- SELECCIÓN {nombre.upper()} ---")
        print(json.dumps(
            resultado,
            ensure_ascii=False,
            indent=2
        ))

        if not resultado.get("ok"):
            print("No se pudo seleccionar este tipo.")
            continue

        # Dar tiempo a DHIME para actualizar sus estaciones.
        time.sleep(8)

        estado = inspeccionar()

        print(
            f"\\n--- SELECTORES DESPUÉS DE {nombre.upper()} ---"
        )
        print(json.dumps(
            estado,
            ensure_ascii=False,
            indent=2
        ))

        guardar(
            f"estado_precipitacion_{nombre.lower()}.json",
            {
                "variable": seleccion,
                "tipo": resultado,
                "selectores": estado,
            },
        )

    print("\\n--- FIN DEL DIAGNÓSTICO ---")
    print("No se descargaron series meteorológicas.")

    input(
        "Revisa los resultados y pulsa Enter para cerrar Chrome..."
    )

finally:
    driver.quit()
