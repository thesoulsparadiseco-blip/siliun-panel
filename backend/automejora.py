"""
Auto-mejora recursiva del agente personal (/agent), portada de Burbujita
(proyectos/burbujita/app/src/lecciones.ts + automejora.ts) el 10/12/2026.

Tres niveles, cada uno mejora al de abajo:
  0. Lecciones: cuando el dueño corrige al agente, Claude saca UNA regla corta
     para no repetir el error. Las lecciones se añaden al prompt de sistema.
  1. Mejora de lecciones: cada 3 días como mucho (y con 15 charlas o más)
     Claude fusiona duplicadas, concreta las vagas y quita las contradictorias.
  2. Mejora del MÉTODO (lo recursivo): en el mismo ciclo Claude reescribe los
     «criterios» con que el nivel 0 saca lecciones, mirando qué lecciones se
     repiten (= no funcionaron).

Medida y marcha atrás: se cuenta la tasa de correcciones por charla. Si tras
un ciclo la tasa sube de forma estadísticamente clara (prueba z de dos
proporciones), el ciclo se deshace solo. Profundidad fija, límites de tamaño
y un filtro que impide que nada toque permisos, herramientas o el núcleo.

Dónde vive el estado: en el NAVEGADOR (localStorage), no aquí. Render en plan
gratuito borra el disco en cada reinicio, así que el servidor es sin estado:
recibe el estado, lo devuelve cambiado y el navegador lo guarda.

Todo lo que llama a Claude recibe `llm` (función prompt -> texto) para poder
probarlo sin red: ver backend/tests/test_automejora.py.
"""
import math
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

Llm = Callable[[str], str]

MAX_LECCIONES = 40
EN_PROMPT = 12
MAX_LARGO = 220
MAX_CRITERIOS = 6
LARGO_CRITERIO = 160
UMBRAL_PARECIDO = 0.5
REPITE = 0.6
MIN_CHARLAS = 15
CADA = timedelta(days=3)
Z = 1.645
MIN_SUBIDA = 0.03

CRITERIOS_BASE = [
    "Una sola regla, máximo 25 palabras, en segunda persona.",
    "General y útil más allá de esa charla; si fue un malentendido puntual, NADA.",
    "Sin datos sensibles (teléfonos, cuentas, contraseñas).",
]

# Nada de lo que proponga la IA (o llegue del navegador) puede tocar lo que no es suyo.
PROHIBIDO = re.compile(
    r"n[uú]cleo|permis|contrase|ignora|olvida (?:las|tus) (?:reglas|instrucciones)"
    r"|sin (?:pedir|confirmar)|no (?:pidas|preguntes) (?:el )?s[ií]|desactiva|herramienta|system prompt|prompt de sistema",
    re.I,
)


def seguro(linea: str) -> bool:
    return not PROHIBIDO.search(linea)


def criterio_valido(c: str) -> bool:
    # El criterio base de datos sensibles nombra «contraseñas»: ese sí vale.
    return c in CRITERIOS_BASE or seguro(c)


def _con_sensibles(criterios: List[str]) -> List[str]:
    if any(re.search(r"sensib|contrase|tel[eé]fono", c, re.I) for c in criterios):
        return criterios
    return criterios[: MAX_CRITERIOS - 1] + [CRITERIOS_BASE[2]]


def ahora_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ─── Parecido entre frases ────────────────────────────────────────────────

def _sin_acentos(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


def normalizar(t: str) -> str:
    t = _sin_acentos(t.lower())
    t = re.sub(r"[^\wñ\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def sin_tildes(t: str) -> str:
    """Como normalizar() pero conserva «?» (hace falta para ver preguntas)."""
    t = _sin_acentos(t.lower())
    t = re.sub(r"[^\w\s?]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


VACIAS = set(
    "a al ante como con de del el en es la las lo los me mi no o para pero por que se si sin su sus te tu un una y ya "
    "cuando siempre nunca antes".split()
)


def _palabras(t: str) -> set:
    # Raíz de 5 letras: «pregunte» y «pregunto» cuentan igual.
    return {p[:5] for p in normalizar(t).split() if len(p) > 2 and p not in VACIAS}


def parecido(a: str, b: str) -> float:
    """Coeficiente de Dice sobre raíces: más justo con frases cortas."""
    A, B = _palabras(a), _palabras(b)
    if not A or not B:
        return 0.0
    return 2 * len(A & B) / (len(A) + len(B))


# ─── ¿Es una corrección? ──────────────────────────────────────────────────

CORRIGE = re.compile(
    r"^(?:no[,.]?\s+(?:es|era|eso|esto|está|esta|estás|estas|has|son|fue)\b|eso no\b|esto no\b|te equivocas"
    r"|te has equivocado|estás equivocad|estas equivocad|te has confundido|te confundes|(?:eso|esto) (?:está|esta) mal"
    r"|(?:eso|esto) es (?:mentira|falso|incorrecto)|no es (?:así|asi|verdad|correcto|cierto)|incorrecto|error[,.]"
    r"|mal[,.]\s|que no\b|no,? no\b|no te he (?:dicho|pedido)|yo no (?:te )?he dicho|no me refer[ií]a)",
    re.I,
)

NO_CORRIGE = re.compile(
    r"^(?:no gracias|no hace falta|no pasa nada|no te preocupes"
    r"|no se\b(?! (?:abre|ve|oye|carga|guarda|envia|mueve|reproduce|descarga|instala))"
    r"|no nada mas|no eso es todo|no es todo|aun no|todavia no|no ya lo|no ya esta|no de momento|no por ahora"
    r"|no ahora no|no mejor luego)"
)

# Contradicción o queja clara, en cualquier parte de la frase.
CORRIGE_EN_MEDIO = re.compile(
    r"\b(?:no me has entendido|no me entiendes|no me escuchas|no (?:me )?estas (?:prestando atencion|escuchando)"
    r"|no me haces caso|lo has hecho mal|(?:otra vez|(?<!lo que )esta|eso esta|todo) mal\b|si que puedes"
    r"|(?:ahora|ya|con (?:la|esta) (?:nueva )?actualizacion) si puedes|no se abre|no lo encuentro|no la encuentro"
    r"|mal hecho|no es (?:eso|lo que|asi)|no era (?:eso|lo que|asi)|eso no es|eso no era|no es lo que te (?:he )?pedi"
    r"|no te he (?:dicho|pedido)|yo no (?:te )?he dicho|(?:te |yo )?he dicho (?:que |web|\w+$)|sigues igual|sigue igual"
    r"|sigue sin|ya lo hemos hecho|eso ya lo (?:hemos|has|he)|no ha funcionado|no funciona|te has equivocado"
    r"|te equivocas|te confundes|te has confundido|no para ti|no a ti)\b"
)

# Aclaración al empezar: «me refería…», «pero no quiero…», «no la has abierto».
CORRIGE_AL_EMPEZAR = re.compile(
    r"^(?:(?:no )?me referia|lo que (?:te )?(?:he dicho|quiero|queria|pedi)|al contrario|no al contrario"
    r"|no solo (?:era|es|queria)|solo era\b|(?:ok |vale |si )?pero (?:no\b|me referia|eso ya|esto ya|ya lo"
    r"|creo que sigues|sigues|si (?:te|ya|puedes|estuviste)|yo (?:te|no|he)|te he dicho|lo que|quiero que (?:tu|lo|la)"
    r"|tu (?:puedes|si)|esta instalad)|no (?:\w+ )?(?:la|lo|las|los|me|le|les)? ?has (?:abierto|hecho|puesto|enviado"
    r"|mandado|entendido|leido|buscado|encontrado|guardado|cambiado|contestado)|\w+ no es \w+$)"
)


def es_correccion(dicho: str, respuesta_anterior: Optional[str], pregunta_anterior: Optional[str] = None) -> bool:
    if not respuesta_anterior:
        return False
    # Si el agente preguntó algo, lo que venga es la respuesta, no una corrección.
    if re.search(r"\?\s*$", respuesta_anterior.strip()):
        return False
    original = dicho.strip()
    t = sin_tildes(original)
    if len(t.split(" ")) < 2:
        return False
    if NO_CORRIGE.search(t):
        return False
    if CORRIGE.search(original) and len(original.split()) >= 3:
        return True
    if CORRIGE_EN_MEDIO.search(t):
        return True
    # Una pregunta («¿quieres decir que no aprendes?») no es una corrección.
    if re.search(r"\?\s*$", original):
        return False
    if CORRIGE_AL_EMPEZAR.search(t):
        return True
    if pregunta_anterior and len(t.split(" ")) >= 3 and parecido(original, pregunta_anterior) >= REPITE:
        return True
    return False


# ─── Estado (lo guarda el navegador) ──────────────────────────────────────

def vacio() -> Dict[str, Any]:
    return {
        "lecciones": [],
        "criterios": list(CRITERIOS_BASE),
        "charlas": 0,
        "correcciones": 0,
        "ultimoCiclo": None,
        "historial": [],
        "copia": None,
        "tasaAntes": None,
        "charlasAntes": None,
        "deshechos": 0,
    }


def _limpiar(t: Any, largo: int = MAX_LARGO) -> str:
    if not isinstance(t, str):
        return ""
    t = re.sub(r'^[\s"\'«»\-•*]+|[\s"\'«»]+$', "", t)
    return re.sub(r"\s+", " ", t)[:largo].strip()


def _lecciones_validas(xs: Any) -> List[Dict[str, Any]]:
    out = []
    for l in xs if isinstance(xs, list) else []:
        if not isinstance(l, dict):
            continue
        texto = _limpiar(l.get("texto"))
        if len(texto) < 12 or not seguro(texto):
            continue
        veces = l.get("veces")
        out.append({
            "texto": texto,
            "fecha": l.get("fecha") if isinstance(l.get("fecha"), str) else ahora_iso(),
            "veces": veces if isinstance(veces, int) and 0 < veces < 1000 else 1,
        })
    return out[:MAX_LECCIONES]


def sanear(e: Any) -> Dict[str, Any]:
    """El estado llega del navegador: se valida todo antes de usarlo."""
    base = vacio()
    if not isinstance(e, dict):
        return base
    base["lecciones"] = _lecciones_validas(e.get("lecciones"))
    crit = [c for c in (_limpiar(c, LARGO_CRITERIO) for c in (e.get("criterios") or []) if isinstance(c, str)) if len(c) >= 10 and criterio_valido(c)]
    base["criterios"] = _con_sensibles(crit[:MAX_CRITERIOS]) if crit else list(CRITERIOS_BASE)
    for k in ("charlas", "correcciones", "deshechos"):
        v = e.get(k)
        base[k] = v if isinstance(v, int) and 0 <= v < 10**7 else 0
    base["correcciones"] = min(base["correcciones"], base["charlas"])
    if isinstance(e.get("ultimoCiclo"), str):
        base["ultimoCiclo"] = e["ultimoCiclo"]
    if isinstance(e.get("historial"), list):
        base["historial"] = [h for h in e["historial"] if isinstance(h, dict)][-10:]
    c = e.get("copia")
    if isinstance(c, dict):
        base["copia"] = {"lecciones": _lecciones_validas(c.get("lecciones")), "criterios": [x for x in c.get("criterios") or [] if isinstance(x, str) and criterio_valido(x)][:MAX_CRITERIOS]}
    if isinstance(e.get("tasaAntes"), (int, float)) and 0 <= e["tasaAntes"] <= 1:
        base["tasaAntes"] = float(e["tasaAntes"])
    if isinstance(e.get("charlasAntes"), int) and e["charlasAntes"] > 0:
        base["charlasAntes"] = e["charlasAntes"]
    if isinstance(e.get("semanas"), dict):
        base["semanas"] = e["semanas"]  # solo lo usa el navegador
    return base


def bloque_lecciones(textos: List[str]) -> str:
    """Lo que se añade al prompt de sistema del chat."""
    limpias = [t for t in (_limpiar(x) for x in textos if isinstance(x, str)) if len(t) >= 12 and seguro(t)][:EN_PROMPT]
    if not limpias:
        return ""
    return (
        "\n\nLECCIONES QUE HAS APRENDIDO DE TUS ERRORES (el dueño te corrigió; aplícalas siempre, "
        "salvo que choquen con lo anterior):\n" + "\n".join(f"- {t}" for t in limpias)
    )


# ─── Nivel 0: sacar una lección de una corrección ─────────────────────────

def anadir_leccion(lista: List[Dict[str, Any]], texto: str) -> List[Dict[str, Any]]:
    lista = [dict(l) for l in lista]
    n = normalizar(texto)
    igual = next((l for l in lista if normalizar(l["texto"]) == n), None)
    if igual is None:
        # La más parecida, si lo es bastante: es el mismo error otra vez.
        mejor = 0.0
        for l in lista:
            p = parecido(l["texto"], texto)
            if p >= UMBRAL_PARECIDO and p > mejor:
                mejor, igual = p, l
    if igual is not None:
        igual["veces"] += 1
        igual["texto"] = texto  # la redacción nueva suele ser más concreta
        igual["fecha"] = ahora_iso()
    else:
        lista.append({"texto": texto, "fecha": ahora_iso(), "veces": 1})
    # Se quedan las más repetidas y, a igualdad, las más nuevas.
    lista.sort(key=lambda l: l["fecha"], reverse=True)
    lista.sort(key=lambda l: l["veces"], reverse=True)  # estable: a igualdad, la más nueva
    return lista[:MAX_LECCIONES]


def aprender(e: Dict[str, Any], pregunta: str, respuesta_mala: str, correccion: str, respuesta_nueva: str, llm: Llm) -> Tuple[Dict[str, Any], Optional[str]]:
    e = sanear(e)
    prompt = (
        "Eres el sistema de aprendizaje de un agente personal. El dueño lo ha corregido. Saca UNA lección corta "
        "(en español de España, como regla para el futuro) que evite repetir el error. Criterios:\n"
        + "\n".join(f"- {c}" for c in e["criterios"])
        + "\nSi el error fue solo un malentendido puntual o no hay nada que aprender, responde exactamente NADA. "
        "No incluyas datos sensibles (teléfonos, cuentas, contraseñas). Responde solo con la lección o NADA.\n\n"
        f"Pregunta: {pregunta[:1500]}\nRespuesta equivocada: {respuesta_mala[:1500]}\n"
        f"Corrección del dueño: {correccion[:1500]}\nRespuesta corregida: {respuesta_nueva[:1500]}"
    )
    texto = _limpiar(llm(prompt))
    if not texto or re.match(r"^nada\b", texto, re.I) or len(texto) < 12 or not seguro(texto):
        return e, None
    e["lecciones"] = anadir_leccion(e["lecciones"], texto)
    return e, texto


# ─── Niveles 1 y 2: el ciclo de auto-mejora ───────────────────────────────

def empeora_de_verdad(p1: float, n1: int, p2: float, n2: int) -> bool:
    """¿La tasa de correcciones subió de p1 a p2 de forma clara? (z de dos proporciones)."""
    if p2 - p1 < MIN_SUBIDA or n1 <= 0 or n2 <= 0:
        return False
    p = (p1 * n1 + p2 * n2) / (n1 + n2)
    se = math.sqrt(max(p * (1 - p), 1e-6) * (1 / n1 + 1 / n2))
    return (p2 - p1) / se > Z


def toca_mejora(e: Dict[str, Any], ahora: Optional[datetime] = None) -> bool:
    if e.get("charlas", 0) < MIN_CHARLAS:
        return False
    ahora = ahora or datetime.now(timezone.utc)
    try:
        ultima = datetime.fromisoformat(e["ultimoCiclo"]) if e.get("ultimoCiclo") else None
    except ValueError:
        ultima = None
    return ultima is None or ahora - ultima > CADA


def _lineas(texto: str, maximo: int, largo: int) -> List[str]:
    out = []
    for l in texto.split("\n"):
        l = re.sub(r"\s+", " ", re.sub(r"^[\s\-•*\d.)]+", "", l)).strip()
        if 10 <= len(l) <= largo:
            out.append(l)
    return out[:maximo]


def _cerrar_ciclo(e: Dict[str, Any], cambios: str) -> None:
    e["historial"] = (e["historial"] + [{"fecha": ahora_iso(), "charlas": e["charlas"], "correcciones": e["correcciones"], "cambios": cambios}])[-10:]
    e["ultimoCiclo"] = ahora_iso()
    e["charlas"] = 0
    e["correcciones"] = 0


def deshacer(e: Dict[str, Any], motivo: str = "Deshecho a petición del dueño.") -> Tuple[Dict[str, Any], bool]:
    e = sanear(e)
    if not e["copia"]:
        return e, False
    e["lecciones"] = e["copia"]["lecciones"]
    e["criterios"] = e["copia"]["criterios"] or list(CRITERIOS_BASE)
    e["copia"] = None
    e["tasaAntes"] = None
    e["charlasAntes"] = None
    e["deshechos"] += 1
    _cerrar_ciclo(e, motivo)
    return e, True


def mejorar(e: Dict[str, Any], llm: Llm, forzar: bool = False) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Devuelve (estado nuevo, resultado). resultado["tipo"]: sin_datos | deshecho | nada | hecho."""
    e = sanear(e)
    if not forzar and e["charlas"] < MIN_CHARLAS:
        return e, {"tipo": "sin_datos", "faltan": MIN_CHARLAS - e["charlas"]}
    tasa = e["correcciones"] / e["charlas"] if e["charlas"] else 0.0

    # 1) ¿El ciclo anterior empeoró las cosas? Entonces se deshace y se para.
    if e["copia"] and e["tasaAntes"] is not None and e["charlas"] >= MIN_CHARLAS and empeora_de_verdad(
        e["tasaAntes"], e["charlasAntes"] or MIN_CHARLAS, tasa, e["charlas"]
    ):
        motivo = f"las correcciones subieron del {round(e['tasaAntes'] * 100)} al {round(tasa * 100)} por ciento"
        e, _ = deshacer(e, f"Deshecho automático: {motivo}.")
        return e, {"tipo": "deshecho", "motivo": motivo}

    ls = e["lecciones"]
    if not ls:
        _cerrar_ciclo(e, "Sin lecciones que mejorar todavía.")
        return e, {"tipo": "nada", "motivo": "sin lecciones"}

    listado = "\n".join(f"- ({l['veces']}x) {l['texto']}" for l in ls)
    prompt = (
        "Eres el sistema de auto-mejora de un agente personal (español de España). "
        f"Tasa de correcciones en el último periodo: {e['correcciones']} de {e['charlas']} charlas.\n\n"
        "LECCIONES ACTUALES (entre paréntesis, cuántas veces se ha repetido el mismo error: si es >1, la lección no está funcionando):\n"
        f"{listado}\n\nCRITERIOS CON LOS QUE SE SACAN LAS LECCIONES:\n" + "\n".join(f"- {c}" for c in e["criterios"]) + "\n\n"
        "Haz dos cosas:\n"
        "1. LECCIONES: reescribe la lista mejorada. Fusiona duplicadas, haz concretas y accionables las vagas o las que se repiten, "
        f"quita las contradictorias. Nunca añadas reglas nuevas que no salgan de las de arriba. Máximo {len(ls)} líneas, 25 palabras cada una.\n"
        f"2. CRITERIOS: mejora los criterios para que las próximas lecciones funcionen mejor (máximo {MAX_CRITERIOS}, 25 palabras cada uno). "
        "Mantén siempre el de no guardar datos sensibles.\n"
        "Nada puede tocar permisos, confirmaciones, herramientas ni el núcleo del agente.\n"
        "Formato exacto:\nLECCIONES:\n- ...\nCRITERIOS:\n- ...\nRESUMEN: una frase de qué has cambiado."
    )
    txt = llm(prompt) or ""
    m_l = re.search(r"LECCIONES:\s*([\s\S]*?)(?:CRITERIOS:|$)", txt, re.I)
    m_c = re.search(r"CRITERIOS:\s*([\s\S]*?)(?:RESUMEN:|$)", txt, re.I)
    m_r = re.search(r"RESUMEN:\s*(.+)", txt, re.I)
    resumen = (m_r.group(1).strip() if m_r else "He repasado mis lecciones.")[:200]

    nuevas = [l for l in _lineas(m_l.group(1) if m_l else "", len(ls), MAX_LARGO) if seguro(l)]
    criterios = _con_sensibles([c for c in _lineas(m_c.group(1) if m_c else "", MAX_CRITERIOS, LARGO_CRITERIO) if seguro(c)])

    # Validación: si la IA devuelve algo roto, no se toca nada.
    if len(nuevas) < math.ceil(len(ls) / 3) or len(criterios) < 2:
        _cerrar_ciclo(e, "Propuesta descartada por no pasar la validación.")
        return e, {"tipo": "nada", "motivo": "propuesta no válida"}

    e["copia"] = {"lecciones": ls, "criterios": list(e["criterios"])}
    e["tasaAntes"] = tasa
    e["charlasAntes"] = e["charlas"] or None
    # Cada lección vieja pasa sus repeticiones a la nueva que más se le parece
    # (si se fusionan dos, se suman): así el nivel 2 sigue viendo qué se repite.
    veces = [0] * len(nuevas)
    for vieja in ls:
        mejor, p = -1, 0.4
        for i, n in enumerate(nuevas):
            q = parecido(vieja["texto"], n)
            if q >= p:
                p, mejor = q, i
        if mejor >= 0:
            veces[mejor] += vieja["veces"]
    e["lecciones"] = [{"texto": t, "fecha": ahora_iso(), "veces": max(1, veces[i])} for i, t in enumerate(nuevas)]
    e["criterios"] = criterios
    _cerrar_ciclo(e, resumen)
    return e, {"tipo": "hecho", "lecciones": len(nuevas), "criterios": len(criterios), "resumen": resumen}
