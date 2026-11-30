import pandas as pd

df = pd.read_csv("output/lluvia_diaria_piloto_2024_2026.csv", parse_dates=["fechaobservacion"],
                 dtype={"codigoestacion": str})
df["codigoestacion"] = df["codigoestacion"].str.zfill(10)
completos = df[df["numero_observaciones"] >= 130]          # solo días casi completos
par = completos.pivot_table(index="fechaobservacion", columns="codigoestacion", values="lluvia_mm_dia")
a, b = "0035095120", "0035167000"                          # Aquitania – AUT y Santa Inés
p = par[[a, b]].dropna()
print(f"Días completos en ambas: {len(p)}")
print(f"Total Aquitania – AUT: {p[a].sum():.0f} mm · Santa Inés: {p[b].sum():.0f} mm · razón {p[a].sum() / p[b].sum():.2f}")
print(f"Correlación diaria: {p[a].corr(p[b]):.2f}")
print(f"Días en que una marcó más de 5 mm y la otra 0: {((p[a] > 5) & (p[b] == 0)).sum()} y {((p[b] > 5) & (p[a] == 0)).sum()}")
print("\nCazadero: ¿días con mínimo mayor que cero? (señal de acumulado)")
print(df[df["codigoestacion"] == "0035090060"]["lluvia_mm_dia"].describe())
