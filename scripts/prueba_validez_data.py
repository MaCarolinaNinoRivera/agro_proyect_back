import pandas as pd

df = pd.read_csv(
    "output/matriz_nacional_lightgbm.csv",
    parse_dates=["fecha"],
)

columnas = [
    "fecha",
    "lluvia_promedio_mm",
    "tiene_dato",
    "lluvia_acum_7d_prom",
    "lluvia_acum_30d_prom",
]

print(
    df[
        (df["fecha"] >= "2026-05-12")
        & (df["fecha"] <= "2026-05-24")
    ][columnas]
    .to_string(index=False)
)
