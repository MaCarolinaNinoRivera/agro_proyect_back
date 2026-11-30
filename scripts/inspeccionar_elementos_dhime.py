
import json
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC

URL = "https://atencionciudadano.ideam.gov.co/"
OUT = Path("output/diagnostico_dhime")
OUT.mkdir(parents=True, exist_ok=True)

options = Options()
options.add_argument("--start-maximized")

driver = webdriver.Chrome(options=options)

try:
    driver.set_page_load_timeout(90)
    driver.get(URL)

    WebDriverWait(driver, 90).until(
        lambda d: d.execute_script(
            "return document.readyState"
        ) == "complete"
    )

    input(
        "\nEspera a que cargue completamente DHIME. "
        "Si aparece un aviso, resuélvelo. "
        "Luego pulsa Enter aquí..."
    )

    # Identificar y activar la pestaña Consultar.
    tab = WebDriverWait(driver, 30).until(
        EC.element_to_be_clickable(
            (By.ID, "ContenedorCiudadano_tablist_first")
        )
    )

    driver.execute_script(
        "arguments[0].click();", tab
    )

    # Esperar a que el panel de consulta esté visible.
    WebDriverWait(driver, 20).until(
        lambda d: any(
            p.is_displayed()
            for p in d.find_elements(
                By.CSS_SELECTOR, '[role="tabpanel"]'
            )
        )
    )

    input(
        "\nLa pestaña Consultar fue activada. "
        "Verifica visualmente la página y pulsa Enter..."
    )

    resultado = driver.execute_script("""
        const tabs = Array.from(
            document.querySelectorAll('[role="tab"]')
        ).map(el => ({
            id: el.id,
            texto: (el.innerText || "").trim(),
            seleccionado:
                el.getAttribute("aria-selected"),
            clase: String(el.className || "")
        }));

        const paneles = Array.from(
            document.querySelectorAll('[role="tabpanel"]')
        ).map((panel, indice) => {
            const visible =
                panel.getBoundingClientRect().width > 0 &&
                panel.getBoundingClientRect().height > 0 &&
                getComputedStyle(panel).display !== "none" &&
                getComputedStyle(panel).visibility !== "hidden";

            const campos = Array.from(
                panel.querySelectorAll(
                    "input, select, textarea, button"
                )
            ).map(el => ({
                tag: el.tagName,
                id: el.id || "",
                tipo: el.type || "",
                nombre: el.name || "",
                texto: (el.innerText || "").trim(),
                valor: el.value || "",
                visible:
                    el.getBoundingClientRect().width > 0 &&
                    el.getBoundingClientRect().height > 0 &&
                    getComputedStyle(el).display !== "none",
                opciones: el.tagName === "SELECT"
                    ? Array.from(el.options).map(o => ({
                        texto: o.text,
                        valor: o.value
                    }))
                    : []
            }));

            return {
                indice,
                visible,
                clase: String(panel.className || ""),
                texto: (panel.innerText || "")
                    .trim().replace(/\\s+/g, " ")
                    .slice(0, 1500),
                campos
            };
        });

        return { tabs, paneles };
    """)

    archivo = OUT / "consulta_detallada.json"
    archivo.write_text(
        json.dumps(resultado, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    print("\n--- PESTAÑAS ---")
    for t in resultado["tabs"]:
        print(t)

    print("\n--- PANELES Y CAMPOS ---")
    for p in resultado["paneles"]:
        print(
            "\\nPanel:", p["indice"],
            "| Visible:", p["visible"],
            "| Clase:", p["clase"]
        )
        print("Contenido:", p["texto"])

        if p["visible"]:
            for campo in p["campos"]:
                print(campo)

    driver.save_screenshot(
        str(OUT / "consulta_detallada.png")
    )

    print("\\nJSON guardado en:", archivo.resolve())
    print("Captura guardada en:", (
        OUT / "consulta_detallada.png"
    ).resolve())

    input(
        "\\nPulsa Enter para cerrar Chrome..."
    )

finally:
    driver.quit()
