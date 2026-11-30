import json
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

URL = "https://atencionciudadano.ideam.gov.co/"
OUT = Path("output/diagnostico_dhime")
OUT.mkdir(parents=True, exist_ok=True)

driver = webdriver.Chrome(options=Options())
driver.maximize_window()

try:
    driver.get(URL)
    input("Espera a que cargue DHIME y pulsa Enter...")

    tab = WebDriverWait(driver, 30).until(
        EC.element_to_be_clickable(
            (By.ID, "ContenedorCiudadano_tablist_first")
        )
    )
    driver.execute_script("arguments[0].click();", tab)

    input("Confirma que estás en Consultar y pulsa Enter...")

    datos = driver.execute_script("""
        const panel = Array.from(
            document.querySelectorAll('[role="tabpanel"]')
        ).find(p => {
            const r = p.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
        });

        if (!panel) return {error: "Panel no encontrado"};

        const selectores = [
            "select",
            ".dijitSelect",
            ".dijitComboBox",
            ".dijitInputContainer",
            "[role='combobox']",
            "[role='listbox']",
            "[role='button']",
            "button",
            "input"
        ];

        const elementos = [];
        const vistos = new Set();

        for (const selector of selectores) {
            for (const el of panel.querySelectorAll(selector)) {
                if (vistos.has(el)) continue;
                vistos.add(el);

                const r = el.getBoundingClientRect();
                const s = getComputedStyle(el);
                const visible = r.width > 0 && r.height > 0 &&
                    s.display !== "none" &&
                    s.visibility !== "hidden";

                if (!visible) continue;

                elementos.push({
                    selector,
                    tag: el.tagName,
                    id: el.id || "",
                    clase: String(el.className || ""),
                    role: el.getAttribute("role"),
                    texto: (el.innerText || el.textContent || "")
                        .trim().replace(/\\s+/g, " ").slice(0, 160),
                    valor: el.value || "",
                    title: el.getAttribute("title"),
                    ariaLabel: el.getAttribute("aria-label"),
                    opciones: el.tagName === "SELECT"
                        ? Array.from(el.options).map(o => ({
                            texto: o.text,
                            valor: o.value
                        }))
                        : []
                });
            }
        }

        return {elementos};
    """)

    ruta = OUT / "controles_consultar.json"
    ruta.write_text(
        json.dumps(datos, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    for e in datos.get("elementos", []):
        print(
            e["tag"],
            "| id:", e["id"],
            "| clase:", e["clase"],
            "| role:", e["role"],
            "| texto:", e["texto"],
            "| valor:", e["valor"]
        )
        if e["opciones"]:
            print("  Opciones:", e["opciones"][:10])

    print("\\nResultado guardado en:", ruta.resolve())
    input("Pulsa Enter para cerrar Chrome...")

finally:
    driver.quit()
