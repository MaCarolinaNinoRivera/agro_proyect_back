import unicodedata

VOCABULARIO_YOLO_WORLD: dict[str, str] = {
    "banana": "banano",
    "plantain": "plátano",
    "strawberry": "fresa",
    "blackberry": "mora",
    "orange": "naranja",
    "tangerine": "mandarina",
    "lime": "limón",
    "lemon": "limón",
    "mango": "mango",
    "papaya": "papaya",
    "pineapple": "piña",
    "watermelon": "patilla",
    "melon": "melón",
    "avocado": "aguacate",
    "passion fruit": "maracuyá",
    "granadilla": "granadilla",
    "guava": "guayaba",
    "tree tomato": "tomate de árbol",
    "naranjilla": "lulo",
    "cape gooseberry": "uchuva",
    "soursop": "guanábana",
    "dragon fruit": "pitahaya",
    "coconut": "coco",
    "apple": "manzana",
    "grape": "uva",
    "tomato": "tomate",
    "onion": "cebolla cabezona",
    "spring onion": "cebolla larga",
    "garlic": "ajo",
    "carrot": "zanahoria",
    "beetroot": "remolacha",
    "cucumber": "pepino cohombro",
    "bell pepper": "pimentón",
    "eggplant": "berenjena",
    "zucchini": "calabacín",
    "pumpkin": "ahuyama",
    "lettuce": "lechuga",
    "cabbage": "repollo",
    "spinach": "espinaca",
    "celery": "apio",
    "broccoli": "brócoli",
    "cauliflower": "coliflor",
    "cilantro": "cilantro",
    "green beans": "habichuela",
    "green peas": "arveja verde",
    "corn cob": "mazorca",
    "potato": "papa",
    "cassava": "yuca",
    "yam": "ñame",
    "radish": "rábano",
    "ginger": "jengibre",
    "egg": "huevo",
    "cheese": "queso campesino",
}

DISTRACTORES_YOLO_WORLD: list[str] = [
    "plastic bag",
    "plastic crate",
    "cardboard box",
    "packaged food",
    "bottle",
    "jar",
    "sack",
    "shelf",
    "person",
    "shoe",
]

CLASES_COCO_ALIMENTOS: dict[str, str] = {
    "banana": "banano",
    "apple": "manzana",
    "orange": "naranja",
    "broccoli": "brócoli",
    "carrot": "zanahoria",
}

SINONIMOS: dict[str, str] = {
    "banana": "banano",
    "bananos": "banano",
    "huevos": "huevo",
    "fresas": "fresa",
    "moras": "mora",
    "zapallo": "ahuyama",
    "calabaza": "ahuyama",
    "frijol verde": "fríjol verde",
    "pimenton": "pimentón",
    "limon": "limón",
    "maracuya": "maracuyá",
}

def _sin_tildes(texto: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn"
    )

_SINONIMOS_SIN_TILDES = {_sin_tildes(k): v for k, v in SINONIMOS.items()}

def normalizar_nombre_producto(nombre: str) -> str:
    """'  Bananos ' → 'banano'; 'Maracuya' → 'maracuyá'."""
    limpio = " ".join(str(nombre).strip().lower().split())
    return SINONIMOS.get(limpio) or _SINONIMOS_SIN_TILDES.get(_sin_tildes(limpio)) or limpio
