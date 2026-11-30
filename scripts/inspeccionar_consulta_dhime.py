
from pathlib import Path
import json

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

URL = "https://atencionciudadano.ideam.gov.co/"
OUT = Path("output/diagnostico_dhime")
OUT.mkdir(parents=True, exist_ok=True)

driver = webdriver.Chrome(options=Options())

try:
    driver.maximize_window()
    driver.get(URL)

    input(
        "Espera a que cargue DHIME y pulsa Enter aquí..."
    )

    tab = WebDriverWait(driver, 30).until(
        EC.element_to_be_clickable(
            (By.ID, "ContenedorCiudadano_tablist_first")
        )
    )
    driver.execute_script("arguments[0].click();", tab)

    input(
        "Confirma que estás en Consultar y pulsa Enter..."
    )

    datos = driver.execute_script("""
        const panel = Array.from(
            document.querySelectorAll('[role="tabpanel"]')
        ).find(p => {
            const r = p.getBoundingClientRect();
            const s = getComputedStyle(p);
            return r.width > 0 && r.height > 0 &&
                   s.display !== "none" &&
                   s.visibility !== "hidden";
        });

        if (!panel) {
            return {error: "No se encontró un panel visible"};
        }

        const campos = Array.from(
            panel.querySelectorAll("input, select, textarea, button")
        ).map(el => {
            const r = el.getBoundingClientRect();
            const s = getComputedStyle(el);

            return {
                tag: el.tagName,
                id: el.id || "",
                tipo: el.type || "",
                nombre: el.name || "",
                texto: (el.innerText || el.textContent || "")
                    .trim().replace(/\\s+/g, " ").slice(0, 100),
                valor: el.value || "",
                visible: r.width > 0 && r.height > 0 &&
                         s.display !== "none" &&
                         s.visibility !== "hidden",
                opciones: el.tagName === "SELECT"
                    ? Array.from(el.options).map(o => ({
                        texto: o.text.trim(),
                        valor: o.value
                    }))
                    : []
            };
        }).filter(c => c.visible);

        return {
            panelTexto: (panel.innerText || "")
                .trim().replace(/\\s+/g, " ").slice(0, 1200),
            campos: campos
        };
    """)

    ruta = OUT / "consulta_campos_visibles.json"
    ruta.write_text(
        json.dumps(datos, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    print("\\n--- CONTENIDO DEL PANEL ---")
    print(datos.get("panelTexto", datos.get("error", "")))

    print("\\n--- CAMPOS VISIBLES ---")
    for campo in datos.get("campos", []):
        print(
            campo["tag"],
            "| id:", campo["id"],
            "| tipo:", campo["tipo"],
            "| valor:", campo["valor"],
            "| texto:", campo["texto"]
        )
        if campo["opciones"]:
            print("  Opciones:", campo["opciones"][:15])

    print("\\nArchivo guardado en:", ruta.resolve())
    input("\\nPulsa Enter para cerrar Chrome...")

finally:
    driver.quit()
