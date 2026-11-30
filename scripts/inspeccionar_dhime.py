from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait

URL = "https://atencionciudadano.ideam.gov.co/"

OUT = Path("output/diagnostico_dhime")
OUT.mkdir(parents=True, exist_ok=True)

options = Options()
options.add_argument("--start-maximized")

driver = webdriver.Chrome(options=options)

try:
    driver.set_page_load_timeout(60)
    driver.get(URL)

    WebDriverWait(driver, 30).until(
        lambda d: d.execute_script(
            "return document.readyState"
        ) == "complete"
    )

    input("Revisa la ventana de Chrome y pulsa Enter aquí...")

    print("\nURL:", driver.current_url)
    print("Título:", driver.title)

    print("\n--- IFRAME ---")
    for iframe in driver.find_elements("tag name", "iframe"):
        print(iframe.get_attribute("outerHTML")[:1000])

    print("\n--- INPUTS ---")
    for element in driver.find_elements("tag name", "input"):
        print(
            "type =", element.get_attribute("type"),
            "| id =", element.get_attribute("id"),
            "| name =", element.get_attribute("name"),
            "| visible =", element.is_displayed(),
        )

    print("\n--- MENSAJES DE ERROR ---")
    errors = driver.execute_script("""
        return Array.from(
            document.querySelectorAll(
                '.hint-title, .jimu-state-error, .esriError'
            )
        ).map(e => ({
            texto: e.innerText,
            html: e.outerHTML.substring(0, 1000)
        }));
    """)

    for error in errors:
        print(error)

    driver.save_screenshot(str(OUT / "inspeccion.png"))

    (OUT / "inspeccion.html").write_text(
        driver.page_source,
        encoding="utf-8",
    )

    print("\nArchivos guardados en:", OUT.resolve())

finally:
    driver.quit()
