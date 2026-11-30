
from pathlib import Path
import time
import traceback

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

URLS = [
    "http://dhime.ideam.gov.co/atencionciudadano/",
    "https://atencionciudadano.ideam.gov.co/",
]

def main():
    carpeta = Path("output/diagnostico_dhime").resolve()
    carpeta.mkdir(parents=True, exist_ok=True)

    opciones = Options()
    opciones.add_argument("--start-maximized")
    opciones.add_argument("--ignore-certificate-errors")

    opciones.add_experimental_option(
        "prefs",
        {"download.default_directory": str(carpeta)}
    )

    driver = None

    try:
        driver = webdriver.Chrome(options=opciones)

        for url in URLS:
            print(f"\nProbando: {url}")

            try:
                driver.get(url)
                time.sleep(5)

                print("URL final:", driver.current_url)
                print("Título:", driver.title)
                print("HTML:", len(driver.page_source), "caracteres")

                archivo = (
                    carpeta /
                    ("http.html" if url.startswith("http://") else "https.html")
                )
                archivo.write_text(
                    driver.page_source,
                    encoding="utf-8"
                )

                checkbox = WebDriverWait(driver, 10).until(
                    EC.presence_of_element_located(
                        (By.CSS_SELECTOR, ".checkbox")
                    )
                )

                print("Selector .checkbox encontrado:", checkbox.tag_name)

            except Exception as exc:
                print("ERROR:", type(exc).__name__, repr(exc))
                traceback.print_exc()

                captura = (
                    carpeta /
                    ("http.png" if url.startswith("http://") else "https.png")
                )
                try:
                    driver.save_screenshot(str(captura))
                    print("Captura guardada:", captura)
                except Exception:
                    pass

    finally:
        if driver is not None:
            driver.quit()

    print("\nDiagnóstico terminado.")
    print("Archivos guardados en:", carpeta)


if __name__ == "__main__":
    main()
