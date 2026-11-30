import pandas as pd

df = pd.read_csv(
    "output/lluvia_diaria_piloto_2024_2026.csv",
    parse_dates=["fechaobservacion"],
)

df["anio"] = df["fechaobservacion"].dt.year

resumen = (
    df.groupby(
        [
            "codigoestacion",
            "anio",
        ],
        as_index=False,
    )
    .agg(
        dias_con_datos=("fechaobservacion", "nunique"),
        numero_observaciones=("numero_observaciones", "sum"),
        lluvia_mm_total=("lluvia_mm_dia", "sum"),
    )
    .sort_values(
        [
            "codigoestacion",
            "anio",
        ]
    )
)

print(resumen.to_string(index=False))
