# Correr: python app.py  →  http://127.0.0.1:5070
"""Herói persistente. Treinas atributos, descansas e lutas contra outros.

A luta é por turnos. Cada ação gasta stamina, e podes tentar fugir.
O treino, o ofício e o descanso demoram tempo real e acabam mesmo com o separador fechado.

O equilíbrio está nas constantes abaixo.
"""

import json
import math
import os
import random
import re
import sqlite3
import threading
import time

from flask import Flask, jsonify, make_response, render_template, request

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE, "herogame.db")
LOCK = threading.Lock()

# --- equilíbrio (é só mudar aqui) ---
TREINO_SEGUNDOS = 30.0
DESCANSO_SEGUNDOS = 15.0
# Depois de uma derrota, lutas, treinos e ofícios ficam fechados este tempo.
INCONSCIENTE_SEGUNDOS = 300.0
ATRIBUTO_INICIAL = 10
DANO_INICIAL = 5
OURO_INICIAL = 0
MAX_RONDAS = 20
# A barra base enche em 6 minutos. Não recupera enquanto treinas.
# O cardio sobe este máximo; a velocidade de recuperação fica na mesma.
STAMINA_MAX = 100.0
STAMINA_POR_SEGUNDO = STAMINA_MAX / 360.0
# 100 de fome duram 24 horas se o HP e a stamina não estiverem a recuperar.
# Cada ponto recuperado de HP ou stamina tira também 0.1 de fome, enquanto recupera.
FOME_MAX = 100.0
FOME_POR_SEGUNDO = FOME_MAX / (24.0 * 3600.0)
FOME_POR_RECUPERACAO = 0.1
# Abaixo disto, HP e stamina recuperam à velocidade da fome + 1%. A 0, o HP perde 1 por hora.
FOME_LIMIAR = 0.25
HP_FOME_POR_SEGUNDO = 1.0 / 3600.0
# Cada ataque ou tentativa de fuga gasta isto. A barra base dá para vinte turnos.
TURNO_STAMINA = 5.0

# O treino não tem prazo: corre até a stamina chegar a zero, ou até ser cancelado.
# `por_segundo` é o ganho real. `gasto` é a stamina gasta por segundo.
# `ganhos` e `segundos` só servem para um treino antigo que ainda esteja a decorrer.
TREINOS = (
    {
        "id": "powerlifting",
        "nome": "Powerlifting",
        "efeito": "+1 Força e +1 Agilidade",
        "custo": 60.0,
        "segundos": 45.0,
        "gasto": 60.0 / 45.0,
        "ganhos": {"forca": 1, "destreza": 1},
        "por_segundo": {"forca": 0.025, "constituicao": 0.015},
    },
    {
        "id": "musculacao",
        "nome": "Musculação",
        "efeito": "+1 Força e +1 Defesa",
        "custo": 60.0,
        "segundos": 45.0,
        "gasto": 60.0 / 45.0,
        "ganhos": {"forca": 1, "constituicao": 1},
        "por_segundo": {"forca": 0.02, "constituicao": 0.02},
    },
    {
        "id": "pliometria",
        "nome": "Pliometria",
        "efeito": "+1 Agilidade",
        "custo": 40.0,
        "segundos": 30.0,
        "gasto": 40.0 / 30.0,
        "ganhos": {"destreza": 1},
        "por_segundo": {"destreza": 0.03, "stamina_max": 0.005},
    },
    {
        "id": "sparring",
        "nome": "Sparring",
        "efeito": "+1 Agilidade e +1 Defesa",
        "custo": 60.0,
        "segundos": 45.0,
        "gasto": 60.0 / 45.0,
        "ganhos": {"destreza": 1, "constituicao": 1},
        "por_segundo": {"destreza": 0.02, "constituicao": 0.02},
    },
    {
        "id": "cardio",
        "nome": "Cardio",
        "efeito": "+1 de stamina máxima",
        "custo": 30.0,
        "segundos": 30.0,
        "gasto": 1.0,
        "ganhos": {"stamina_max": 1},
        "por_segundo": {"stamina_max": 0.03},
    },
)
TREINOS_POR_ID = {treino["id"]: treino for treino in TREINOS}

# O equipamento e os consumíveis ficam no inventário.
# Vender devolve metade do preço. Se estiver equipada, o bónus sai.
# Os consumíveis não se vendem: tomam-se quando quiseres.
# Nos consumíveis, stamina e fome só entram quando o alimento mexe nessa barra.
MERCADO = (
    {
        "id": "agua",
        "nome": "Água",
        "compra": "a Água",
        "efeito": "+5 ⚡",
        "preco": 1,
        "tipo": "comida",
        "grupo": "alimentacao",
        "stamina": 5,
    },
    {
        "id": "farinha",
        "nome": "Farinha",
        "compra": "a Farinha",
        "efeito": "-1 ⚡ +2 🍖",
        "preco": 1,
        "tipo": "comida",
        "grupo": "alimentacao",
        "stamina": -1,
        "fome": 2,
    },
    {
        "id": "pao",
        "nome": "Pão",
        "compra": "o Pão",
        "efeito": "+10 🍖",
        "preco": 4,
        "tipo": "comida",
        "grupo": "alimentacao",
        "fome": 10,
    },
    {
        "id": "carne_crua",
        "nome": "Carne crua",
        "compra": "a Carne crua",
        "efeito": "-5 ⚡ +15 🍖",
        "preco": 10,
        "tipo": "comida",
        "grupo": "alimentacao",
        "stamina": -5,
        "fome": 15,
    },
    {
        "id": "carne_assada",
        "nome": "Carne assada",
        "compra": "a Carne assada",
        "efeito": "+20 🍖",
        "preco": 30,
        "tipo": "comida",
        "grupo": "alimentacao",
        "fome": 20,
    },
    {
        "id": "faca",
        "nome": "Faca",
        "compra": "a Faca",
        "efeito": "+4 💪 -1 🏃",
        "preco": 25,
        "tipo": "unico",
        "slot": "arma",
        "slot_nome": "Arma",
        "ganhos": {"forca": 4, "destreza": -1},
    },
    {
        "id": "lanca",
        "nome": "Lança",
        "compra": "a Lança",
        "efeito": "+20 💪 -5 🏃 · duas mãos",
        "preco": 75,
        "tipo": "unico",
        "slot": "arma",
        "slot_nome": "Arma",
        "slots": ("arma", "escudo"),
        "ganhos": {"forca": 20, "destreza": -5},
    },
    {
        "id": "arco",
        "nome": "Arco",
        "compra": "o Arco",
        "efeito": "+10 💪 · duas mãos",
        "preco": 175,
        "tipo": "unico",
        "slot": "arma",
        "slot_nome": "Arma",
        "slots": ("arma", "escudo"),
        "ganhos": {"forca": 10},
    },
    {
        "id": "adaga",
        "nome": "Adaga",
        "compra": "a Adaga",
        "efeito": "+12 💪 -2 🏃",
        "preco": 150,
        "tipo": "unico",
        "slot": "arma",
        "slot_nome": "Arma",
        "ganhos": {"forca": 12, "destreza": -2},
    },
    {
        "id": "machado",
        "nome": "Machado",
        "compra": "o Machado",
        "efeito": "+35 💪 -15 🏃 · duas mãos",
        "preco": 300,
        "tipo": "unico",
        "slot": "arma",
        "slot_nome": "Arma",
        "slots": ("arma", "escudo"),
        "ganhos": {"forca": 35, "destreza": -15},
    },
    {
        "id": "mangual",
        "nome": "Mangual",
        "compra": "o Mangual",
        "efeito": "+30 💪 -15 🏃",
        "preco": 450,
        "tipo": "unico",
        "slot": "arma",
        "slot_nome": "Arma",
        "ganhos": {"forca": 30, "destreza": -15},
    },
    {
        "id": "besta",
        "nome": "Besta",
        "compra": "a Besta",
        "efeito": "+15 💪 · duas mãos",
        "preco": 500,
        "tipo": "unico",
        "slot": "arma",
        "slot_nome": "Arma",
        "slots": ("arma", "escudo"),
        "ganhos": {"forca": 15},
    },
    {
        "id": "maca",
        "nome": "Maça",
        "compra": "a Maça",
        "efeito": "+28 💪 -8 🏃",
        "preco": 600,
        "tipo": "unico",
        "slot": "arma",
        "slot_nome": "Arma",
        "ganhos": {"forca": 28, "destreza": -8},
    },
    {
        "id": "martelo",
        "nome": "Martelo de Guerra",
        "compra": "o Martelo de Guerra",
        "efeito": "+30 💪 -8 🏃",
        "preco": 700,
        "tipo": "unico",
        "slot": "arma",
        "slot_nome": "Arma",
        "ganhos": {"forca": 30, "destreza": -8},
    },
    {
        "id": "alabarda",
        "nome": "Alabarda",
        "compra": "a Alabarda",
        "efeito": "+35 💪 -12 🏃 · duas mãos",
        "preco": 900,
        "tipo": "unico",
        "slot": "arma",
        "slot_nome": "Arma",
        "slots": ("arma", "escudo"),
        "ganhos": {"forca": 35, "destreza": -12},
    },
    {
        "id": "espada",
        "nome": "Espada",
        "compra": "a Espada",
        "efeito": "+25 💪 -4 🏃",
        "preco": 1100,
        "tipo": "unico",
        "slot": "arma",
        "slot_nome": "Arma",
        "ganhos": {"forca": 25, "destreza": -4},
    },
    {
        "id": "montante",
        "nome": "Montante",
        "compra": "o Montante",
        "efeito": "+40 💪 -15 🏃 · duas mãos",
        "preco": 2500,
        "tipo": "unico",
        "slot": "arma",
        "slot_nome": "Arma",
        "slots": ("arma", "escudo"),
        "ganhos": {"forca": 40, "destreza": -15},
    },
    {
        "id": "broquel",
        "nome": "Broquel",
        "compra": "o Broquel",
        "efeito": "-1 🏃 +6 🛡️",
        "preco": 50,
        "tipo": "unico",
        "slot": "escudo",
        "slot_nome": "Escudo",
        "ganhos": {"destreza": -1, "armadura": 6},
    },
    {
        "id": "escudo_redondo",
        "nome": "Escudo redondo",
        "compra": "o Escudo redondo",
        "efeito": "-2 🏃 +12 🛡️",
        "preco": 125,
        "tipo": "unico",
        "slot": "escudo",
        "slot_nome": "Escudo",
        "ganhos": {"destreza": -2, "armadura": 12},
    },
    {
        "id": "escudo_cavaleiro",
        "nome": "Escudo de cavaleiro",
        "compra": "o Escudo de cavaleiro",
        "efeito": "-4 🏃 +20 🛡️",
        "preco": 300,
        "tipo": "unico",
        "slot": "escudo",
        "slot_nome": "Escudo",
        "ganhos": {"destreza": -4, "armadura": 20},
    },
    {
        "id": "escudo_torre",
        "nome": "Escudo de torre",
        "compra": "o Escudo de torre",
        "efeito": "-10 🏃 +35 🛡️",
        "preco": 600,
        "tipo": "unico",
        "slot": "escudo",
        "slot_nome": "Escudo",
        "ganhos": {"destreza": -10, "armadura": 35},
    },
    {
        "id": "couro",
        "nome": "Couro",
        "compra": "o Couro",
        "efeito": "-2 🏃 +5 🛡️",
        "preco": 250,
        "tipo": "unico",
        "slot": "corpo",
        "slot_nome": "Tronco",
        "ganhos": {"destreza": -2, "armadura": 5},
    },
    {
        "id": "cota",
        "nome": "Cota de malha",
        "compra": "a Cota de malha",
        "efeito": "-5 🏃 +15 🛡️",
        "preco": 750,
        "tipo": "unico",
        "slot": "corpo",
        "slot_nome": "Tronco",
        "ganhos": {"destreza": -5, "armadura": 15},
    },
    {
        "id": "brigantina",
        "nome": "Brigantina",
        "compra": "a Brigantina",
        "efeito": "-8 🏃 +20 🛡️",
        "preco": 1100,
        "tipo": "unico",
        "slot": "corpo",
        "slot_nome": "Tronco",
        "ganhos": {"destreza": -8, "armadura": 20},
    },
    {
        "id": "peitoral",
        "nome": "Peitoral",
        "compra": "o Peitoral",
        "efeito": "-12 🏃 +30 🛡️",
        "preco": 2500,
        "tipo": "unico",
        "slot": "corpo",
        "slot_nome": "Tronco",
        "ganhos": {"destreza": -12, "armadura": 30},
    },
    {
        "id": "placas",
        "nome": "Armadura de placas",
        "compra": "a Armadura de placas",
        "efeito": "-15 🏃 +40 🛡️",
        "preco": 4000,
        "tipo": "unico",
        "slot": "tudo",
        "slot_nome": "Tudo",
        "slots": ("cabeca", "corpo", "calcas", "pes", "maos"),
        "ganhos": {"destreza": -15, "armadura": 40},
    },
    {
        "id": "coifa",
        "nome": "Coifa de malha",
        "compra": "a Coifa de malha",
        "efeito": "-1 🏃 +4 🛡️",
        "preco": 250,
        "tipo": "unico",
        "slot": "cabeca",
        "slot_nome": "Cabeça",
        "ganhos": {"destreza": -1, "armadura": 4},
    },
    {
        "id": "capacete",
        "nome": "Capacete de ferro",
        "compra": "o Capacete de ferro",
        "efeito": "-3 🏃 +8 🛡️",
        "preco": 450,
        "tipo": "unico",
        "slot": "cabeca",
        "slot_nome": "Cabeça",
        "ganhos": {"destreza": -3, "armadura": 8},
    },
    {
        "id": "elmo",
        "nome": "Elmo",
        "compra": "o Elmo",
        "efeito": "-4 🏃 +10 🛡️",
        "preco": 600,
        "tipo": "unico",
        "slot": "cabeca",
        "slot_nome": "Cabeça",
        "ganhos": {"destreza": -4, "armadura": 10},
    },
    {
        "id": "couro_calcas",
        "nome": "Couro",
        "compra": "o Couro das calças",
        "efeito": "-1 🏃 +4 🛡️",
        "preco": 175,
        "tipo": "unico",
        "slot": "calcas",
        "slot_nome": "Calças",
        "ganhos": {"destreza": -1, "armadura": 4},
    },
    {
        "id": "chausses",
        "nome": "Chausses de malha",
        "compra": "as Chausses de malha",
        "efeito": "-3 🏃 +10 🛡️",
        "preco": 550,
        "tipo": "unico",
        "slot": "calcas",
        "slot_nome": "Calças",
        "ganhos": {"destreza": -3, "armadura": 10},
    },
    {
        "id": "grevas",
        "nome": "Grevas",
        "compra": "as Grevas",
        "efeito": "-6 🏃 +18 🛡️",
        "preco": 1400,
        "tipo": "unico",
        "slot": "calcas",
        "slot_nome": "Calças",
        "ganhos": {"destreza": -6, "armadura": 18},
    },
    {
        "id": "couro_botas",
        "nome": "Couro",
        "compra": "o Couro das botas",
        "efeito": "-1 🏃 +3 🛡️",
        "preco": 125,
        "tipo": "unico",
        "slot": "pes",
        "slot_nome": "Botas",
        "ganhos": {"destreza": -1, "armadura": 3},
    },
    {
        "id": "biqueira",
        "nome": "Biqueira de ferro",
        "compra": "a Biqueira de ferro",
        "efeito": "-2 🏃 +6 🛡️",
        "preco": 300,
        "tipo": "unico",
        "slot": "pes",
        "slot_nome": "Botas",
        "ganhos": {"destreza": -2, "armadura": 6},
    },
    {
        "id": "sollerets",
        "nome": "Sollerets",
        "compra": "os Sollerets",
        "efeito": "-4 🏃 +12 🛡️",
        "preco": 800,
        "tipo": "unico",
        "slot": "pes",
        "slot_nome": "Botas",
        "ganhos": {"destreza": -4, "armadura": 12},
    },
    {
        "id": "couro_luvas",
        "nome": "Couro",
        "compra": "o Couro das luvas",
        "efeito": "+2 🛡️",
        "preco": 75,
        "tipo": "unico",
        "slot": "maos",
        "slot_nome": "Luvas",
        "ganhos": {"armadura": 2},
    },
    {
        "id": "malha_luvas",
        "nome": "Malha",
        "compra": "a Malha das luvas",
        "efeito": "-1 🏃 +5 🛡️",
        "preco": 225,
        "tipo": "unico",
        "slot": "maos",
        "slot_nome": "Luvas",
        "ganhos": {"destreza": -1, "armadura": 5},
    },
    {
        "id": "aco_luvas",
        "nome": "Aço",
        "compra": "o Aço das luvas",
        "efeito": "-3 🏃 +10 🛡️",
        "preco": 650,
        "tipo": "unico",
        "slot": "maos",
        "slot_nome": "Luvas",
        "ganhos": {"destreza": -3, "armadura": 10},
    },
)

# Bónus do catálogo anterior. Serve só para acertar o herói que já os tinha equipados.
GANHOS_ANTIGOS = {
    "faca": {"forca": 4},
    "espada": {"forca": 10},
    "arco": {"forca": 5, "destreza": 8},
    "machado": {"forca": 16},
    "botas": {"destreza": 8},
    "cota": {"armadura": 4},
    "peitoral": {"armadura": 7},
    "elmo": {"armadura": 3},
    "luvas": {"forca": 4, "destreza": 6},
    "cinto": {"constituicao": 6},
    "amuleto": {"stamina_max": 40},
}
PRECO_ANTIGO = {
    "faca": 16,
    "espada": 40,
    "arco": 40,
    "machado": 64,
    "botas": 24,
    "cota": 32,
    "peitoral": 56,
    "elmo": 24,
    "luvas": 36,
    "cinto": 40,
    "amuleto": 28,
}
# Consumíveis que saíram do mercado. Quem ainda os tiver recebe metade do preço.
PRECO_CONSUMIVEL_ANTIGO = {
    "pocao": 8,
    "cantil": 8,
    "refeicao": 16,
}
MERCADO_POR_ID = {item["id"]: item for item in MERCADO}

# HP regenera sozinho: 1 ponto a cada 10 segundos, mesmo parado.
HP_POR_SEGUNDO = 0.1

# Cada sítio junta ofícios diferentes. Correm até a stamina acabar.
# `gasto` é stamina por segundo.
# Numa hora, a 100%, ganhas 30% dos stats recomendados e ouro = soma recomendada × 4 × (⚡/s / 0.3)^0.5.
# Para começar, cada stat tem de chegar a 25% do recomendado.
GANHO_STAT_OFICIO = 0.3
GANHO_OURO_OFICIO = 4.0
OURO_OFICIO_STAMINA_BASE = 0.3
# A 100%, cada segundo de trabalho dá 1 XP nesse ofício. A eficiência também corta a XP.
XP_OFICIO_POR_SEGUNDO = 1.0
# Gorjetas do empregado de mesa: extra aleatório, cresce em log com a XP desse ofício.
# Com 100 de XP, o valor esperado ≈ o ouro normal do turno (p.ex. ~19 💰 por 100 ⚡ a 100%).
EMPREGADO_GORJETA_XP_REF = 100.0
EMPREGADO_GORJETA_SORTE_MIN = 0.65
EMPREGADO_GORJETA_SORTE_MAX = 1.35
SITIOS = (
    {
        "id": "taberna",
        "nome": "Taberna",
        "oficios": (
            {"id": "empregado", "nome": "Empregado de mesa", "bonus": "gorjetas", "gasto": 0.1, "recomendado": {"destreza": 20, "inteligencia": 10}},
            {"id": "assador", "nome": "Assador", "bonus": "carne assada", "gasto": 0.25, "recomendado": {"forca": 40, "destreza": 20, "constituicao": 20}},
            {"id": "cozinheiro", "nome": "Cozinheiro", "bonus": "comida", "gasto": 0.25, "recomendado": {"destreza": 60, "inteligencia": 30, "constituicao": 30}},
            {"id": "taberneiro", "nome": "Taberneiro", "bonus": "renda passiva", "gasto": 0.2, "recomendado": {"inteligencia": 100}},
        ),
    },
    {
        "id": "campo",
        "nome": "Campo",
        "oficios": (
            {"id": "lenhador", "nome": "Lenhador", "bonus": "madeira", "gasto": 0.4, "recomendado": {"forca": 100, "constituicao": 50}},
            {"id": "agricultor", "nome": "Agricultor", "bonus": "comida", "gasto": 0.25, "recomendado": {"forca": 50, "constituicao": 25}},
            {"id": "pastor", "nome": "Pastor", "bonus": "gado", "gasto": 0.2, "recomendado": {"inteligencia": 15, "constituicao": 30}},
            {"id": "moleiro", "nome": "Moleiro", "bonus": "farinha", "gasto": 0.1, "recomendado": {"forca": 20, "inteligencia": 40}},
        ),
    },
    {
        "id": "mercado",
        "nome": "Mercado",
        "oficios": (
            {"id": "padeiro", "nome": "Padeiro", "bonus": "pão", "gasto": 0.25, "recomendado": {"forca": 50}},
            {"id": "talhante", "nome": "Talhante", "bonus": "carne crua", "gasto": 0.2, "recomendado": {"forca": 40, "constituicao": 20}},
            {"id": "comerciante", "nome": "Comerciante", "bonus": "itens do mercado", "gasto": 0.05, "recomendado": {"destreza": 20, "inteligencia": 80}},
        ),
    },
    {
        "id": "oficina",
        "nome": "Oficina",
        "oficios": (
            {"id": "ferreiro", "nome": "Ferreiro", "bonus": "itens de ferro", "gasto": 0.4, "recomendado": {"forca": 100, "inteligencia": 50, "constituicao": 50}},
            {"id": "armeiro", "nome": "Armeiro", "bonus": "armas e armaduras", "gasto": 0.5, "recomendado": {"forca": 150, "inteligencia": 80, "constituicao": 60}},
            {"id": "alfaiate", "nome": "Alfaiate", "bonus": "roupa", "gasto": 0.1, "recomendado": {"destreza": 50, "inteligencia": 80}},
            {"id": "oleiro", "nome": "Oleiro", "bonus": "itens de barro", "gasto": 0.1, "recomendado": {"destreza": 80, "inteligencia": 80}},
            {"id": "carpinteiro", "nome": "Carpinteiro", "bonus": "itens de madeira", "gasto": 0.25, "recomendado": {"forca": 100, "destreza": 100, "inteligencia": 100}},
        ),
    },
    {
        "id": "quartel",
        "nome": "Quartel",
        "oficios": (
            {"id": "guarda", "nome": "Guarda", "bonus": "armas", "gasto": 0.2, "recomendado": {"forca": 100, "destreza": 100, "constituicao": 100}},
            {"id": "mercenario", "nome": "Mercenário", "bonus": "armas", "gasto": 0.3, "recomendado": {"forca": 100, "destreza": 100, "inteligencia": 50, "constituicao": 100}},
            {"id": "batedor", "nome": "Batedor", "bonus": "espionagem", "gasto": 0.3, "recomendado": {"destreza": 200, "inteligencia": 200}},
            {"id": "lanceiro", "nome": "Lanceiro", "bonus": "armas longas", "gasto": 0.3, "recomendado": {"forca": 150, "destreza": 150, "constituicao": 150}},
            {"id": "arqueiro", "nome": "Arqueiro", "bonus": "arco", "gasto": 0.2, "recomendado": {"forca": 200, "destreza": 200, "inteligencia": 100}},
            {"id": "espadachim", "nome": "Espadachim", "bonus": "espadas", "gasto": 0.3, "recomendado": {"forca": 200, "destreza": 150, "constituicao": 200}},
            {"id": "cavaleiro", "nome": "Cavaleiro", "bonus": "cavalo", "gasto": 0.4, "recomendado": {"forca": 200, "destreza": 150, "inteligencia": 100, "constituicao": 150}},
        ),
    },
    {
        "id": "hospital",
        "nome": "Hospital",
        "oficios": (
            {"id": "herborista", "nome": "Herborista", "bonus": "ervas", "gasto": 0.1, "recomendado": {"destreza": 50, "inteligencia": 100}},
            {"id": "enfermeiro", "nome": "Enfermeiro", "bonus": "regeneração", "gasto": 0.05, "recomendado": {"inteligencia": 200}},
            {"id": "boticario", "nome": "Boticário", "bonus": "remédios", "gasto": 0.05, "recomendado": {"inteligencia": 300}},
            {"id": "medico", "nome": "Médico", "bonus": "regeneração", "gasto": 0.1, "recomendado": {"inteligencia": 500}},
        ),
    },
)
PROFISSOES = tuple(oficio for sitio in SITIOS for oficio in sitio["oficios"])
PROFISSOES_POR_ID = {profissao["id"]: profissao for profissao in PROFISSOES}
ORDEM_STATS = ("forca", "destreza", "inteligencia", "constituicao")
SIMBOLOS = {
    "forca": "💪",
    "destreza": "🏃",
    "inteligencia": "🧠",
    "constituicao": "❤️",
    "armadura": "🛡️",
    "ouro": "💰",
}
MINIMO_OFICIO = 0.25


ATRIBUTOS = (
    ("forca", "Força"),
    ("destreza", "Agilidade"),
    ("inteligencia", "Inteligência"),
    ("constituicao", "HP"),
)
# Os ajustes são face ao herói. O progresso é o que a vitória paga.
# Soma-se a Força, Agilidade e HP. Uma luta gasta pouca stamina, mas custa HP
# e pode deixar-te inconsciente. Por isso cada vitória rende um pouco mais
# do que o treino feito com a mesma stamina. A lista vai do mais fraco ao mais perigoso.
OPONENTES = (
    {"id": "rato", "nome": "Rato", "forca": -8, "destreza": -6, "constituicao": -4, "progresso": 0.15},
    {"id": "lobo", "nome": "Lobo", "forca": -4, "destreza": -3, "constituicao": -2, "progresso": 0.2},
    {"id": "zumbi", "nome": "Zumbi", "forca": -2, "destreza": -1, "constituicao": -1, "progresso": 0.25},
    {"id": "esqueleto", "nome": "Esqueleto", "forca": 0, "destreza": 0, "constituicao": 0, "progresso": 0.3},
    {"id": "aranha", "nome": "Aranha gigante", "forca": 3, "destreza": 2, "constituicao": 2, "progresso": 0.4},
    {"id": "troll", "nome": "Troll", "forca": 6, "destreza": 3, "constituicao": 4, "progresso": 0.5},
    {"id": "dragao", "nome": "Dragão", "forca": 10, "destreza": 5, "constituicao": 6, "progresso": 0.7},
)
OPONENTES_POR_ID = {oponente["id"]: oponente for oponente in OPONENTES}
NOME_RE = re.compile(r"^[0-9A-Za-zÀ-ÿ' -]{2,24}$")

app = Flask(__name__)
app.json.ensure_ascii = False


def modificador(valor):
    """Tabela de D&D: 10 é +0, e cada 2 pontos mudam o modificador em 1."""
    return (valor - 10) // 2


def pv_maximo(constituicao):
    """O HP máximo. Cada ponto de constituição conta."""
    return max(1, constituicao)


def cobrar_recuperacao(heroi, pontos):
    if pontos <= 0:
        return
    heroi["fome"] = round(max(0.0, float(heroi.get("fome") or 0) - float(pontos) * FOME_POR_RECUPERACAO), 3)


def fator_recuperacao(fome):
    """A 25% ou mais, recupera tudo. Abaixo disso, a velocidade é a fome + 1%."""
    if fome < FOME_MAX * FOME_LIMIAR:
        return (max(0.0, float(fome)) + 1.0) / 100.0
    return 1.0


def taxas_corpo(heroi):
    """Taxas atuais de HP, stamina e fome. A fome desce com o tempo e com o que se recupera."""
    fome = float(heroi.get("fome") or 0)
    teto_pv = float(pv_maximo(heroi["constituicao"]))
    teto_stamina = float(heroi.get("stamina_max") or STAMINA_MAX)
    fator = fator_recuperacao(fome)
    if float(heroi["pv"]) < teto_pv - 1e-9:
        pv_taxa = HP_POR_SEGUNDO * fator
    else:
        pv_taxa = 0.0
    if fome <= 0 and float(heroi["pv"]) > 0:
        pv_taxa -= HP_FOME_POR_SEGUNDO
    if a_gastar_stamina(heroi):
        stamina_taxa = float(heroi.get("stamina_taxa") or 0.0)
        if stamina_taxa < 0 and float(heroi["stamina"]) <= 1e-9:
            stamina_taxa = 0.0
    elif float(heroi["stamina"]) < teto_stamina - 1e-9:
        stamina_taxa = STAMINA_POR_SEGUNDO * fator
    else:
        stamina_taxa = 0.0
    recuperado = max(0.0, pv_taxa) + max(0.0, stamina_taxa)
    fome_taxa = 0.0 if fome <= 0 else -(FOME_POR_SEGUNDO + recuperado * FOME_POR_RECUPERACAO)
    return pv_taxa, stamina_taxa, fome_taxa


def taxa_fome(heroi):
    return -taxas_corpo(heroi)[2]


def sincronizar_corpo(heroi, agora):
    """Avança HP, stamina e fome até `agora`, ou até a stamina acabar."""
    if heroi.get("fome") is None:
        heroi["fome"] = FOME_MAX
    if float(heroi.get("fome_em") or 0) <= 0:
        heroi["fome"] = FOME_MAX
        heroi["fome_em"] = agora
    if float(heroi.get("pv_em") or 0) <= 0:
        heroi["pv"] = min(float(pv_maximo(heroi["constituicao"])), float(heroi["pv"]))
        heroi["pv_em"] = agora
    if float(heroi.get("stamina_em") or 0) <= 0:
        heroi["stamina"] = float(STAMINA_MAX)
        heroi["stamina_em"] = agora
    inicio = min(float(heroi["fome_em"]), float(heroi["pv_em"]), float(heroi["stamina_em"]))
    t = inicio
    teto_pv = float(pv_maximo(heroi["constituicao"]))
    teto_stamina = float(heroi.get("stamina_max") or STAMINA_MAX)
    for _ in range(200000):
        if t >= agora - 1e-9:
            break
        pv_taxa, stamina_taxa, fome_taxa = taxas_corpo(heroi)
        dt = agora - t
        if 0 < float(heroi["fome"]) < FOME_MAX * FOME_LIMIAR:
            dt = min(dt, 1.0)
        if pv_taxa > 0:
            dt = min(dt, (teto_pv - float(heroi["pv"])) / pv_taxa)
        elif pv_taxa < 0 and float(heroi["pv"]) > 0:
            dt = min(dt, float(heroi["pv"]) / (-pv_taxa))
        if stamina_taxa > 0:
            dt = min(dt, (teto_stamina - float(heroi["stamina"])) / stamina_taxa)
        elif stamina_taxa < 0 and float(heroi["stamina"]) > 0:
            dt = min(dt, float(heroi["stamina"]) / (-stamina_taxa))
        if fome_taxa < 0 and float(heroi["fome"]) > 0:
            dt = min(dt, float(heroi["fome"]) / (-fome_taxa))
            limiar = FOME_MAX * FOME_LIMIAR
            if float(heroi["fome"]) > limiar:
                dt = min(dt, (float(heroi["fome"]) - limiar) / (-fome_taxa))
        if dt <= 1e-9:
            if float(heroi["pv"]) >= teto_pv:
                heroi["pv"] = teto_pv
            if float(heroi["stamina"]) >= teto_stamina:
                heroi["stamina"] = teto_stamina
            if float(heroi["fome"]) <= 0:
                heroi["fome"] = 0.0
            elif abs(float(heroi["fome"]) - FOME_MAX * FOME_LIMIAR) < 1e-6:
                heroi["fome"] = FOME_MAX * FOME_LIMIAR
            t += 1e-6
            continue
        heroi["pv"] = float(heroi["pv"]) + pv_taxa * dt
        heroi["stamina"] = float(heroi["stamina"]) + stamina_taxa * dt
        heroi["fome"] = float(heroi["fome"]) + fome_taxa * dt
        t += dt
        if stamina_taxa < 0 and heroi["stamina"] <= 1e-6:
            heroi["stamina"] = 0.0
            heroi["_esgotou_em"] = t
            break
        if heroi["pv"] <= 1e-9:
            heroi["pv"] = 0.0
            if not inconsciente(heroi, t):
                heroi["inconsciente_ate"] = t + INCONSCIENTE_SEGUNDOS
    heroi["pv"] = round(min(teto_pv, max(0.0, float(heroi["pv"]))), 3)
    heroi["stamina"] = round(min(teto_stamina, max(0.0, float(heroi["stamina"]))), 3)
    heroi["fome"] = round(min(FOME_MAX, max(0.0, float(heroi["fome"]))), 3)
    marca = heroi.get("_esgotou_em") or agora
    heroi["pv_em"] = marca
    heroi["stamina_em"] = marca
    heroi["fome_em"] = marca


def momento_stamina_zero(heroi):
    """Quando a stamina chega a zero, se estiver a ser gasta. Senão, nada."""
    if not a_gastar_stamina(heroi):
        return None
    taxa = float(heroi.get("stamina_taxa") or 0.0)
    if taxa >= 0:
        return None
    stamina = float(heroi.get("stamina") or 0)
    marca = float(heroi.get("stamina_em") or 0)
    if stamina <= 1e-9:
        return marca
    return marca + stamina / (-taxa)


def fome_no_instante(heroi, momento):
    sync = heroi.get("_fome_sync")
    if not sync:
        return float(heroi.get("fome") or 0)
    fome = float(sync["fome"])
    inicio = float(sync["em"])
    if momento <= inicio:
        return fome
    troca = sync.get("troca")
    if troca is not None and troca <= inicio:
        return max(0.0, fome - (momento - inicio) * sync["taxa_depois"])
    if troca is None or momento <= troca:
        return max(0.0, fome - (momento - inicio) * sync["taxa"])
    meio = max(0.0, fome - max(0.0, troca - inicio) * sync["taxa"])
    return max(0.0, meio - (momento - troca) * sync["taxa_depois"])


def sincronizar_fome(heroi, agora):
    """A fome desce com o tempo. A primeira leitura só marca o relógio."""
    if heroi.get("fome") is None:
        heroi["fome"] = FOME_MAX
    if float(heroi.get("fome_em") or 0) <= 0:
        heroi["fome"] = FOME_MAX
        heroi["fome_em"] = agora
        heroi["_fome_sync"] = {"fome": FOME_MAX, "em": agora, "taxa": 0.0, "troca": None, "taxa_depois": 0.0}
        return
    inicio = float(heroi["fome_em"])
    fome = float(heroi["fome"])
    taxa = taxa_fome(heroi)
    troca = momento_stamina_zero(heroi)
    heroi["_fome_sync"] = {
        "fome": fome,
        "em": inicio,
        "taxa": taxa,
        "troca": troca,
        "taxa_depois": FOME_POR_SEGUNDO,
    }
    heroi["fome"] = round(fome_no_instante(heroi, agora), 3)
    heroi["fome_em"] = agora


def sincronizar_pv(heroi, agora):
    """Sobe o HP até ao máximo. A 0 de fome, perde 1 HP por hora e não regenera."""
    teto = float(pv_maximo(heroi["constituicao"]))
    if heroi.get("pv_em", 0) <= 0:
        heroi["pv"] = min(teto, float(heroi["pv"]))
        heroi["pv_em"] = agora
        return
    inicio = float(heroi["pv_em"])
    pv = float(heroi["pv"])
    fome_inicio = fome_no_instante(heroi, inicio)
    zero_em = None
    if fome_inicio <= 0:
        zero_em = inicio
    else:
        sync = heroi.get("_fome_sync") or {}
        taxa = float(sync.get("taxa") or 0)
        troca = sync.get("troca")
        lenta = float(sync.get("taxa_depois") or FOME_POR_SEGUNDO)
        if troca is not None and troca <= inicio:
            taxa = lenta
            troca = None
        if taxa > 0:
            if troca is None or troca <= inicio or fome_inicio - (troca - inicio) * taxa > 0:
                if troca is None or troca <= inicio:
                    zero_em = inicio + fome_inicio / taxa
                else:
                    meio = fome_inicio - (troca - inicio) * taxa
                    zero_em = troca + meio / lenta
            else:
                zero_em = inicio + fome_inicio / taxa
    if zero_em is not None and zero_em < inicio:
        zero_em = inicio
    if zero_em is None or zero_em >= agora:
        if pv < teto:
            pv = min(teto, pv + max(0.0, agora - inicio) * HP_POR_SEGUNDO)
    else:
        if pv < teto and zero_em > inicio:
            pv = min(teto, pv + (zero_em - inicio) * HP_POR_SEGUNDO)
        pv = max(0.0, pv - max(0.0, agora - zero_em) * HP_FOME_POR_SEGUNDO)
        if pv <= 0 and not inconsciente(heroi, agora):
            heroi["inconsciente_ate"] = agora + INCONSCIENTE_SEGUNDOS
    heroi["pv"] = round(min(teto, pv), 3)
    heroi["pv_em"] = agora


def texto_numero(valor):
    """1 fica 1, 10.5 fica 10.5. O ponto é a casa decimal."""
    valor = round(float(valor), 3)
    if abs(valor - round(valor)) < 0.0005:
        return str(int(round(valor)))
    return f"{valor:.3f}".rstrip("0").rstrip(".")


def texto_ritmo(valor):
    return texto_numero(valor)


def texto_hora(valor):
    """Por hora chega uma casa decimal. 30 fica 30, 65.199 fica 65.2."""
    valor = round(float(valor), 1)
    if abs(valor - round(valor)) < 0.05:
        return str(int(round(valor)))
    return f"{valor:.1f}"


def simbolo_de(chave):
    if chave == "stamina_max":
        return "⚡"
    return SIMBOLOS.get(chave, chave)


def ritmo_treino(treino):
    return " ".join(
        f"+{texto_ritmo(valor)} {simbolo_de(chave)}/s"
        for chave, valor in treino["por_segundo"].items()
    )


def fator_oficio(valor, minimo, recomendado):
    """1 no recomendado, metade no mínimo, e menos ainda por baixo disso."""
    valor = max(0.0, float(valor))
    minimo = float(minimo)
    recomendado = float(recomendado)
    if valor >= recomendado:
        return 1.0
    if recomendado <= minimo:
        return 0.0
    if valor >= minimo:
        return 0.5 + 0.5 * (valor - minimo) / (recomendado - minimo)
    if minimo <= 0:
        return 0.0
    return 0.5 * valor / minimo


def eficiencia(heroi, profissao):
    """A stat mais curta marca o passo. O mínimo é 25% do recomendado."""
    fatores = []
    for chave in ORDEM_STATS:
        recomendado = profissao["recomendado"].get(chave)
        if not recomendado:
            continue
        fatores.append(fator_oficio(heroi.get(chave) or 0, minimo_stat(recomendado), recomendado))
    if not fatores:
        return 1.0
    return min(fatores)


def minimo_stat(recomendado):
    return float(recomendado) * MINIMO_OFICIO


def simbolo_stat(chave, valor):
    return {"stat": chave, "simbolo": SIMBOLOS[chave], "valor": texto_numero(valor)}


def fator_ouro_oficio(profissao):
    """A 0.3 ⚡/s o fator é 1. Mais gasto dá mais ouro, mas só ~√."""
    gasto = float(profissao["gasto"])
    if gasto <= 0:
        return 0.0
    return (gasto / OURO_OFICIO_STAMINA_BASE) ** 0.5


def ritmo_oficio(heroi, profissao):
    """Ganhos e stamina, já com a eficiência, todos por segundo."""
    ritmo = eficiencia(heroi, profissao)
    partes = [{
        "sinal": "+",
        "simbolo": SIMBOLOS["ouro"],
        "valor": texto_ritmo(
            sum(float(valor) for valor in profissao["recomendado"].values())
            * GANHO_OURO_OFICIO
            * ritmo
            * fator_ouro_oficio(profissao)
            / 3600.0
        ),
    }]
    for chave in ORDEM_STATS:
        recomendado = profissao["recomendado"].get(chave)
        if not recomendado:
            continue
        partes.append({
            "sinal": "+",
            "simbolo": SIMBOLOS[chave],
            "valor": texto_ritmo(float(recomendado) * GANHO_STAT_OFICIO * ritmo / 3600.0),
        })
    partes.append({
        "sinal": "+",
        "simbolo": "XP",
        "valor": texto_ritmo(XP_OFICIO_POR_SEGUNDO * ritmo),
    })
    partes.append({
        "sinal": "-",
        "simbolo": "⚡",
        "valor": texto_ritmo(profissao["gasto"]),
    })
    return partes


def stats_curtos(heroi, profissao):
    """Stats abaixo de 25% do recomendado. Sem isto o ofício não começa."""
    faltas = []
    for chave in ORDEM_STATS:
        recomendado = profissao["recomendado"].get(chave)
        if not recomendado:
            continue
        preciso = minimo_stat(recomendado)
        tens = float(heroi.get(chave) or 0)
        if tens + 0.0005 < preciso:
            faltas.append({
                "stat": chave,
                "simbolo": SIMBOLOS[chave],
                "tens": texto_numero(tens),
                "precisas": texto_numero(preciso),
            })
    return faltas


def porque_nao_chega(heroi, profissao):
    faltas = stats_curtos(heroi, profissao)
    if not faltas:
        return ""
    partes = [f"{falta['simbolo']} tens {falta['tens']}, são precisos {falta['precisas']}" for falta in faltas]
    return "Não chega. " + ". ".join(partes) + "."


def ganhos_da_profissao(heroi, profissao, agora=None):
    if agora is None:
        agora = time.time()
    segundos = max(0.0, agora - float(heroi["ocupado_ate"] or agora))
    ritmo = eficiencia(heroi, profissao)
    horas = segundos / 3600.0
    ganhos = {
        chave: float(valor) * GANHO_STAT_OFICIO * ritmo * horas
        for chave, valor in profissao["recomendado"].items()
    }
    ganhos["ouro"] = (
        sum(float(valor) for valor in profissao["recomendado"].values())
        * GANHO_OURO_OFICIO
        * ritmo
        * fator_ouro_oficio(profissao)
        * horas
    )
    return ganhos


def texto_duracao(segundos):
    """75 fica 1m 15s. Abaixo de um minuto, só os segundos."""
    total = max(0, int(round(float(segundos))))
    horas = total // 3600
    minutos = (total % 3600) // 60
    resto = total % 60
    if horas:
        return f"{horas}h {minutos}m {resto}s"
    if minutos:
        return f"{minutos}m {resto}s"
    return f"{resto}s"


def xp_do_oficio(heroi, oficio_id):
    return float((heroi.get("oficios_xp") or {}).get(oficio_id) or 0)


def somar_xp_oficio(heroi, oficio_id, ganho):
    mapa = dict(heroi.get("oficios_xp") or {})
    mapa[oficio_id] = round(float(mapa.get(oficio_id) or 0) + float(ganho), 3)
    heroi["oficios_xp"] = mapa


def gorjetas_empregado(heroi, ouro_trabalho, xp=None):
    """Extra aleatório do empregado de mesa. Escala em log com a XP desse ofício."""
    ouro_trabalho = float(ouro_trabalho or 0)
    if ouro_trabalho <= 0:
        return 0.0
    if xp is None:
        xp = xp_do_oficio(heroi, "empregado")
    xp = float(xp or 0)
    if xp <= 0:
        return 0.0
    fator_xp = math.log1p(xp) / math.log1p(EMPREGADO_GORJETA_XP_REF)
    if fator_xp <= 0:
        return 0.0
    esperado = ouro_trabalho * fator_xp
    sorte = random.uniform(EMPREGADO_GORJETA_SORTE_MIN, EMPREGADO_GORJETA_SORTE_MAX)
    return round(esperado * sorte, 3)


def fechar_profissao(heroi, fim, verbo):
    profissao = PROFISSOES_POR_ID.get(heroi["ocupado_alvo"])
    nome = profissao["nome"] if profissao else "ofício"
    inicio = float(heroi.get("ocupado_ate") or fim)
    segundos = max(0.0, float(fim) - inicio)
    parciais = {}
    ganho_xp = 0.0
    gorjetas = 0.0
    if profissao:
        parciais = ganhos_da_profissao(heroi, profissao, fim)
        aplicar_ganhos(heroi, parciais)
        ganho_xp = XP_OFICIO_POR_SEGUNDO * eficiencia(heroi, profissao) * segundos
        if profissao["id"] == "empregado":
            xp_antes = xp_do_oficio(heroi, "empregado")
            xp_gorjetas = xp_antes + min(ganho_xp, EMPREGADO_GORJETA_XP_REF)
            gorjetas = gorjetas_empregado(heroi, parciais.get("ouro") or 0, xp_gorjetas)
            if gorjetas > 0:
                aplicar_ganhos(heroi, {"ouro": gorjetas})
        somar_xp_oficio(heroi, profissao["id"], ganho_xp)
    heroi["ocupado_tipo"] = ""
    heroi["ocupado_alvo"] = ""
    heroi["ocupado_ate"] = 0
    heroi["ocupado_total"] = 0
    heroi["stamina_taxa"] = 0.0
    nota = f"{verbo} {nome}. Trabalhaste {texto_duracao(segundos)}."
    descricao = descrever_ganhos(parciais)
    if descricao:
        nota = f"{nota} {descricao}."
    if gorjetas > 0:
        nota = f"{nota} +{texto_numero(gorjetas)} 💰 de gorjetas."
    if texto_numero(ganho_xp) != "0":
        nota = f"{nota} +{texto_numero(ganho_xp)} XP."
    heroi["notas"].append(com_stamina_gasta(nota, heroi))
    heroi["notas"] = heroi["notas"][-20:]


def descrever_ganhos(ganhos):
    partes = []
    for chave, valor in ganhos.items():
        texto = texto_numero(valor)
        if texto == "0":
            continue
        partes.append(f"+{texto} {simbolo_de(chave)}")
    return " ".join(partes)


def com_stamina_max(nota, heroi, ganhos):
    if not ganhos or not ganhos.get("stamina_max"):
        return nota
    if nota.endswith("."):
        nota = nota[:-1]
    return f"{nota}. Ficas com {texto_numero(heroi['stamina_max'])} de stamina máxima."


def marcar_stamina_inicio(heroi, agora=None):
    """Guarda a stamina do início. Numa sessão já a decorrer, reconstrói o valor."""
    if not a_gastar_stamina(heroi) or heroi.get("stamina_inicio") is not None:
        return
    if agora is None:
        agora = time.time()
    taxa = abs(float(heroi.get("stamina_taxa") or 0.0))
    inicio_sessao = float(heroi.get("ocupado_ate") or agora)
    marca = float(heroi.get("stamina_em") or agora)
    ja = taxa * max(0.0, marca - inicio_sessao)
    heroi["stamina_inicio"] = float(heroi["stamina"]) + ja


def com_stamina_gasta(nota, heroi, gasto=None):
    if gasto is None:
        inicio = heroi.get("stamina_inicio")
        heroi["stamina_inicio"] = None
        if inicio is None:
            return nota
        gasto = max(0.0, float(inicio) - float(heroi["stamina"]))
    else:
        gasto = max(0.0, float(gasto))
    if texto_numero(gasto) == "0":
        return nota
    if nota.endswith("."):
        return f"{nota} Gastaste {texto_numero(gasto)} ⚡."
    return f"{nota}. Gastaste {texto_numero(gasto)} ⚡."


def inconsciente(heroi, agora=None):
    if agora is None:
        agora = time.time()
    return float(heroi.get("inconsciente_ate") or 0) > agora


def sem_limite(heroi):
    return heroi["ocupado_tipo"] in ("treino", "profissao") and not heroi["ocupado_total"]


def a_gastar_stamina(heroi):
    return heroi["ocupado_tipo"] in ("treino", "profissao")


def ouro_total(heroi):
    return float(heroi["ouro"]) + float(heroi.get("ouro_frac") or 0)


def definir_ouro(heroi, total):
    total = round(max(0.0, float(total)), 3)
    heroi["ouro"] = int(total)
    heroi["ouro_frac"] = round(total - heroi["ouro"], 3)


def duracao_treino(heroi, fim):
    if heroi.get("ocupado_total"):
        total = float(heroi["ocupado_total"])
        feito = total - max(0.0, float(heroi["ocupado_ate"]) - float(fim))
        return max(0.0, min(total, feito))
    inicio = float(heroi.get("ocupado_ate") or fim)
    return max(0.0, float(fim) - inicio)


def ganhos_do_treino(heroi, treino, agora=None):
    """Ganho já feito. Sem prazo, é o ritmo vezes os segundos. Com prazo antigo, é a fração."""
    if agora is None:
        agora = time.time()
    if heroi["ocupado_total"]:
        fracao = fracao_treino(heroi, agora)
        return {chave: valor * fracao for chave, valor in treino["ganhos"].items()}
    segundos = max(0.0, agora - float(heroi["ocupado_ate"] or agora))
    return {chave: valor * segundos for chave, valor in treino["por_segundo"].items()}


def fracao_treino(heroi, agora=None):
    total = float(heroi["ocupado_total"] or 0)
    if total <= 0:
        return 0.0
    if agora is None:
        agora = time.time()
    feito = total - max(0.0, heroi["ocupado_ate"] - agora)
    return min(1.0, max(0.0, feito / total))


def probabilidade_acerto(agilidade, agilidade_deles):
    """Acertas na proporção da tua agilidade face à soma das duas."""
    minha = max(0.0, float(agilidade))
    deles = max(0.0, float(agilidade_deles))
    total = minha + deles
    if total <= 0:
        return 0.5
    return minha / total


def probabilidade_fuga(agilidade, agilidade_deles):
    """Metade, mais a diferença das agilidades a dividir pela soma."""
    minha = max(0.0, float(agilidade))
    deles = max(0.0, float(agilidade_deles))
    total = minha + deles
    if total <= 0:
        return 0.5
    return min(1.0, max(0.0, 0.5 + (minha - deles) / total))


def dano_do_atributo_antigo(forca):
    """O golpe fixo equivalente ao antigo 1d8 mais o modificador."""
    return max(1, DANO_INICIAL + (forca - 10) // 2)


def linha(texto, tipo):
    return {"texto": texto, "tipo": tipo}


def novo_lutador(nome, forca, destreza, constituicao, pv, armadura=0):
    return {
        "nome": nome,
        "forca": forca,
        "destreza": destreza,
        "constituicao": constituicao,
        "armadura": armadura,
        "pv": pv,
        "pv_max": pv_maximo(constituicao),
        "eu": False,
    }


def aplicar_dano(dano, armadura):
    """A armadura anula dano até ao próprio valor. O resto passa."""
    anulado = min(max(0.0, float(dano)), max(0.0, float(armadura)))
    return float(dano) - anulado, anulado


def atacar(atacante, defensor, registo):
    quem = "tu" if atacante["eu"] else "inimigo"
    sujeito = "Tu" if atacante["eu"] else atacante["nome"]
    sorte = random.random()
    if sorte >= probabilidade_acerto(atacante["destreza"], defensor["destreza"]):
        verbo = "falhas" if atacante["eu"] else "falha"
        registo.append(linha(f"{sujeito} {verbo}.", quem))
        return

    dano = atacante["forca"]
    sofrido, anulado = aplicar_dano(dano, defensor.get("armadura") or 0)
    defensor["pv"] = max(0, defensor["pv"] - sofrido)
    if atacante["eu"]:
        resto = f"{defensor['nome']} fica com {texto_numero(defensor['pv'])} ❤️."
    else:
        resto = f"Ficas com {texto_numero(defensor['pv'])} ❤️."
    if anulado > 0 and sofrido <= 0:
        golpe = "a armadura anula o golpe"
    elif anulado > 0:
        verbo = "causas" if atacante["eu"] else "causa"
        golpe = f"{verbo} {texto_numero(sofrido)}. A armadura anula {texto_numero(anulado)}"
    else:
        verbo = "causas" if atacante["eu"] else "causa"
        golpe = f"{verbo} {texto_numero(sofrido)}"

    if atacante["eu"]:
        registo.append(linha(f"Tu acertas e {golpe}. {resto}", quem))
    else:
        registo.append(linha(f"{sujeito} acerta e {golpe}. {resto}", quem))


def stat_oponente(base, ajuste):
    return max(1, int(float(base) + ajuste))


def ficha_oponente(heroi, oponente):
    forca = stat_oponente(heroi["forca"], oponente["forca"])
    destreza = stat_oponente(heroi["destreza"], oponente["destreza"])
    constituicao = stat_oponente(heroi["constituicao"], oponente["constituicao"])
    return novo_lutador(oponente["nome"], forca, destreza, constituicao, pv_maximo(constituicao))


def ganhos_da_vitoria(oponente):
    valor = oponente["progresso"]
    return {"forca": valor, "destreza": valor, "constituicao": valor}


def lista_oponentes(heroi):
    lista = []
    for oponente in OPONENTES:
        if oponente["nome"].lower() == heroi["nome"].lower():
            continue
        ficha = ficha_oponente(heroi, oponente)
        lista.append({
            "id": oponente["id"],
            "nome": oponente["nome"],
            "forca": ficha["forca"],
            "destreza": ficha["destreza"],
            "hp": ficha["pv"],
            "progresso": texto_numero(oponente["progresso"]),
            "acerto": int(round(100 * probabilidade_acerto(heroi["destreza"], ficha["destreza"]))),
        })
    return lista


def lutador_heroi(heroi):
    tu = novo_lutador(
        "Tu", heroi["forca"], heroi["destreza"], heroi["constituicao"], heroi["pv"], heroi.get("armadura") or 0
    )
    tu["eu"] = True
    return tu


def lutador_da_luta(luta):
    return novo_lutador(
        luta["nome"], luta["forca"], luta["destreza"], luta["constituicao"], luta["pv"], luta.get("armadura") or 0
    )


def acrescentar_combate(heroi, registo):
    heroi["combate"].extend(registo)
    heroi["combate"] = heroi["combate"][-40:]


def fechar_luta(heroi, registo, notas):
    acrescentar_combate(heroi, registo)
    log = list(heroi.get("combate") or [])
    for nota in notas:
        heroi["notas"].append({"texto": nota, "combate": log})
    heroi["notas"] = heroi["notas"][-20:]
    heroi["luta"] = None


def concluir_turno(heroi, luta, tu, inimigo, registo):
    """Guarda o HP. Se alguém caiu, fecha a luta."""
    heroi["pv"] = max(0, tu["pv"])
    luta["pv"] = max(0, inimigo["pv"])
    if inimigo["pv"] <= 0:
        ganhos = ganhos_da_vitoria(luta)
        aplicar_ganhos(heroi, ganhos)
        subida = descrever_ganhos(ganhos)
        registo.append(linha(
            f"Vitória. {subida}. Ficas com {texto_numero(heroi['pv'])}/{texto_numero(pv_maximo(heroi['constituicao']))} ❤️.",
            "vitoria",
        ))
        fechar_luta(heroi, registo, [com_stamina_gasta(f"Vitória contra {luta['nome']}. {subida}.", heroi, luta.get("stamina_gasta"))])
        return
    if tu["pv"] <= 0:
        heroi["pv"] = 0
        heroi["inconsciente_ate"] = time.time() + INCONSCIENTE_SEGUNDOS
        registo.append(linha("Derrota. Ficas inconsciente durante 5 minutos.", "derrota"))
        fechar_luta(heroi, registo, [com_stamina_gasta(f"Derrota contra {luta['nome']}. Ficas inconsciente durante 5 minutos.", heroi, luta.get("stamina_gasta"))])
        return
    heroi["luta"] = luta
    acrescentar_combate(heroi, registo)


def iniciar_luta(heroi, oponente):
    inimigo = ficha_oponente(heroi, oponente)
    heroi["luta"] = {
        "id": oponente["id"],
        "nome": inimigo["nome"],
        "forca": inimigo["forca"],
        "destreza": inimigo["destreza"],
        "constituicao": inimigo["constituicao"],
        "armadura": inimigo["armadura"],
        "pv": inimigo["pv"],
        "pv_max": inimigo["pv_max"],
        "progresso": oponente["progresso"],
        "stamina_gasta": 0.0,
    }
    heroi["combate"] = [linha(
        f"Enfrentas {inimigo['nome']} ({texto_numero(inimigo['pv'])} ❤️).",
        "sistema",
    )]


def gastar_turno(heroi):
    if heroi["stamina"] < TURNO_STAMINA:
        return "Não tens ⚡ que chegue. Cada turno gasta 5 ⚡."
    heroi["stamina"] = round(heroi["stamina"] - TURNO_STAMINA, 3)
    luta = heroi.get("luta")
    if luta is not None:
        luta["stamina_gasta"] = round(float(luta.get("stamina_gasta") or 0) + TURNO_STAMINA, 3)
    return ""


def turno_atacar(heroi):
    luta = heroi["luta"]
    tu = lutador_heroi(heroi)
    inimigo = lutador_da_luta(luta)
    registo = []
    atacar(tu, inimigo, registo)
    if inimigo["pv"] > 0:
        atacar(inimigo, tu, registo)
    concluir_turno(heroi, luta, tu, inimigo, registo)


def turno_fugir(heroi):
    luta = heroi["luta"]
    tu = lutador_heroi(heroi)
    inimigo = lutador_da_luta(luta)
    registo = []
    if random.random() < probabilidade_fuga(heroi["destreza"], luta["destreza"]):
        registo.append(linha(f"Fugiste de {luta['nome']}.", "sistema"))
        fechar_luta(heroi, registo, [com_stamina_gasta(f"Fugiste de {luta['nome']}.", heroi, luta.get("stamina_gasta"))])
        return
    registo.append(linha("Não conseguiste fugir.", "sistema"))
    atacar(inimigo, tu, registo)
    concluir_turno(heroi, luta, tu, inimigo, registo)


def aplicar_ganhos(heroi, ganhos):
    for chave, valor in ganhos.items():
        if chave == "ouro":
            definir_ouro(heroi, ouro_total(heroi) + valor)
            continue
        if chave == "stamina_max":
            heroi["stamina_max"] = round(float(heroi.get("stamina_max") or STAMINA_MAX) + valor, 3)
            continue
        if chave == "constituicao":
            antes = pv_maximo(heroi["constituicao"])
            heroi["constituicao"] = round(heroi["constituicao"] + valor, 3)
            heroi["pv"] = round(heroi["pv"] + max(0, pv_maximo(heroi["constituicao"]) - antes), 3)
            continue
        heroi[chave] = round(heroi[chave] + valor, 3)


def retirar_ganhos(heroi, ganhos):
    """Tira o bónus de uma peça que se guarda. Não desce abaixo de zero."""
    for chave, valor in ganhos.items():
        if chave == "stamina_max":
            heroi["stamina_max"] = round(max(1.0, float(heroi.get("stamina_max") or STAMINA_MAX) - valor), 3)
            heroi["stamina"] = min(float(heroi["stamina"]), heroi["stamina_max"])
            continue
        if chave == "constituicao":
            heroi["constituicao"] = round(max(1.0, heroi["constituicao"] - valor), 3)
            heroi["pv"] = min(float(heroi["pv"]), pv_maximo(heroi["constituicao"]))
            continue
        heroi[chave] = round(max(0.0, float(heroi[chave]) - valor), 3)


def aplicar_treino(heroi, treino):
    aplicar_ganhos(heroi, treino["ganhos"])
    nota = f"{treino['nome']} concluído. Treinaste {texto_duracao(duracao_treino(heroi, time.time()))}. {treino['efeito']}."
    heroi["notas"].append(com_stamina_max(com_stamina_gasta(nota, heroi), heroi, treino["ganhos"]))


def acabar_por_stamina(heroi, momento):
    """O treino pára quando a stamina chega a zero. O ganho é a parte já feita."""
    if heroi["ocupado_tipo"] == "profissao":
        fechar_profissao(heroi, momento, "Acabou a stamina no")
        return
    treino = TREINOS_POR_ID.get(heroi["ocupado_alvo"])
    nome = treino["nome"] if treino else "treino"
    segundos = duracao_treino(heroi, momento)
    descricao = ""
    if treino:
        parciais = ganhos_do_treino(heroi, treino, momento)
        aplicar_ganhos(heroi, parciais)
        descricao = descrever_ganhos(parciais)
    heroi["ocupado_tipo"] = ""
    heroi["ocupado_alvo"] = ""
    heroi["ocupado_ate"] = 0
    heroi["ocupado_total"] = 0
    heroi["stamina_taxa"] = 0.0
    nota = f"Acabou a stamina no {nome}. Treinaste {texto_duracao(segundos)}."
    if descricao:
        nota = f"{nota} {descricao}."
    heroi["notas"].append(com_stamina_max(com_stamina_gasta(nota, heroi), heroi, parciais if treino else None))
    heroi["notas"] = heroi["notas"][-20:]


def sincronizar_stamina(heroi, agora):
    """Recupera stamina até `agora`. Durante o treino, gasta em vez de recuperar."""
    if heroi.get("stamina_em", 0) <= 0:
        heroi["stamina"] = float(STAMINA_MAX)
        heroi["stamina_em"] = agora
        return
    if a_gastar_stamina(heroi):
        taxa = float(heroi.get("stamina_taxa") or 0.0)
        aberto = sem_limite(heroi)
        if taxa < 0:
            if heroi["stamina"] <= 1e-9:
                heroi["_esgotou_em"] = heroi["stamina_em"]
                return
            limite = heroi["stamina_em"] + heroi["stamina"] / (-taxa)
            if aberto:
                if limite <= agora:
                    heroi["stamina"] = 0.0
                    heroi["stamina_em"] = limite
                    heroi["_esgotou_em"] = limite
                    return
                decorrido = max(0.0, agora - heroi["stamina_em"])
                heroi["stamina"] = max(0.0, heroi["stamina"] + decorrido * taxa)
                heroi["stamina_em"] = agora
                return
            fim = min(agora, heroi["ocupado_ate"])
            if limite < heroi["ocupado_ate"] - 0.05 and limite <= agora:
                heroi["stamina"] = 0.0
                heroi["stamina_em"] = limite
                heroi["_esgotou_em"] = limite
                return
            decorrido = max(0.0, fim - heroi["stamina_em"])
            heroi["stamina"] = max(0.0, heroi["stamina"] + decorrido * taxa)
            heroi["stamina_em"] = fim
            if agora < heroi["ocupado_ate"]:
                return
        elif aberto:
            heroi["stamina_em"] = agora
            return
        elif agora < heroi["ocupado_ate"]:
            heroi["stamina_em"] = agora
            return
        else:
            heroi["stamina_em"] = max(heroi["stamina_em"], heroi["ocupado_ate"])
    teto = float(heroi.get("stamina_max") or STAMINA_MAX)
    if heroi["stamina"] >= teto:
        heroi["stamina"] = teto
        heroi["stamina_em"] = agora
        return
    inicio = float(heroi["stamina_em"])
    decorrido = max(0.0, agora - inicio)
    taxa = STAMINA_POR_SEGUNDO
    limiar = FOME_MAX * FOME_LIMIAR
    fome_inicio = fome_no_instante(heroi, inicio)
    if fome_inicio < limiar:
        ganho = decorrido * taxa * 0.5
    else:
        cruza = None
        sync = heroi.get("_fome_sync") or {}
        queda = float(sync.get("taxa") or 0)
        troca = sync.get("troca")
        if queda > 0:
            if troca is None or inicio < troca:
                falta = fome_inicio - limiar
                cruza = inicio + falta / queda
                if troca is not None and cruza > troca:
                    meio = fome_inicio - (troca - inicio) * queda
                    cruza = troca + max(0.0, meio - limiar) / FOME_POR_SEGUNDO
            else:
                cruza = inicio + (fome_inicio - limiar) / FOME_POR_SEGUNDO
        if cruza is not None and inicio < cruza < agora:
            ganho = (cruza - inicio) * taxa + (agora - cruza) * taxa * 0.5
        else:
            ganho = decorrido * taxa
    heroi["stamina"] = min(teto, heroi["stamina"] + ganho)
    heroi["stamina_em"] = agora


def concluir(heroi, agora=None):
    """Aplica treino ou descanso se o tempo já passou. Devolve True se mudou alguma coisa."""
    if not heroi["ocupado_tipo"]:
        return False
    if sem_limite(heroi):
        return False
    if agora is None:
        agora = time.time()
    if agora < heroi["ocupado_ate"]:
        return False

    if heroi["ocupado_tipo"] == "treino" and heroi["ocupado_alvo"] in TREINOS_POR_ID:
        aplicar_treino(heroi, TREINOS_POR_ID[heroi["ocupado_alvo"]])
    elif heroi["ocupado_tipo"] == "treino" and heroi["ocupado_alvo"] in dict(ATRIBUTOS):
        # Sessão antiga, ainda a decorrer quando os treinos mudaram.
        aplicar_ganhos(heroi, {heroi["ocupado_alvo"]: 1})
        nome = dict(ATRIBUTOS)[heroi["ocupado_alvo"]]
        heroi["notas"].append(f"Treino de {nome} concluído (+1).")
    elif heroi["ocupado_tipo"] == "descanso":
        teto = pv_maximo(heroi["constituicao"])
        cobrar_recuperacao(heroi, max(0.0, teto - float(heroi["pv"])))
        heroi["pv"] = teto
        heroi["notas"].append("Descansaste. HP no máximo.")

    heroi["notas"] = heroi["notas"][-20:]
    heroi["ocupado_tipo"] = ""
    heroi["ocupado_alvo"] = ""
    heroi["ocupado_ate"] = 0
    heroi["ocupado_total"] = 0
    heroi["stamina_taxa"] = 0.0
    return True


def slots_item(item):
    if item.get("slots"):
        return tuple(item["slots"])
    return (item["slot"],)


def uma_mao(item):
    return item.get("slot") == "arma" and not item.get("slots")


def normalizar_equipados(heroi):
    """O equipamento antigo era só o id. Agora cada peça diz em que sítio está."""
    novos = []
    for entrada in heroi.get("equipados") or []:
        if isinstance(entrada, str):
            item = MERCADO_POR_ID.get(entrada)
            if item is None or item.get("tipo") != "unico":
                continue
            novos.append({"id": entrada, "slot": item["slot"]})
        elif isinstance(entrada, dict) and entrada.get("id"):
            novos.append({"id": entrada["id"], "slot": entrada.get("slot") or ""})
    heroi["equipados"] = novos


def quantidade_item(heroi, item_id):
    return sum(1 for atual in heroi.get("itens") or [] if atual == item_id)


def copias_equipadas(heroi, item_id):
    return [entrada for entrada in heroi.get("equipados") or [] if entrada.get("id") == item_id]


def slots_equipados(entrada):
    item = MERCADO_POR_ID.get(entrada.get("id"))
    if item is None:
        return ()
    if item.get("slots"):
        return tuple(item["slots"])
    return (entrada.get("slot") or item["slot"],)


def inventario_publico(heroi):
    normalizar_equipados(heroi)
    lista = []
    usados = {}
    for item_id in heroi["itens"]:
        item = MERCADO_POR_ID.get(item_id)
        if item is None or item["tipo"] != "unico":
            continue
        indice = usados.get(item_id, 0)
        usados[item_id] = indice + 1
        equipadas = copias_equipadas(heroi, item_id)
        entrada = equipadas[indice] if indice < len(equipadas) else None
        zona = entrada["slot"] if entrada else item["slot"]
        zonas = list(slots_equipados(entrada)) if entrada else list(slots_item(item))
        lista.append({
            "chave": item["id"] + "-" + str(indice),
            "id": item["id"],
            "copia": indice,
            "nome": item["nome"],
            "efeito": item["efeito"],
            "slot": item["slot_nome"],
            "zona": zona,
            "zonas": zonas,
            "equipado": entrada is not None,
            "quantidade": 1,
            "consumivel": False,
            "tipo": "unico",
        })
    vistos = set()
    for item_id in heroi["itens"]:
        item = MERCADO_POR_ID.get(item_id)
        if item is None or item["tipo"] == "unico" or item_id in vistos:
            continue
        vistos.add(item_id)
        lista.append({
            "chave": item["id"],
            "id": item["id"],
            "copia": 0,
            "nome": item["nome"],
            "efeito": item["efeito"],
            "slot": "",
            "zona": "consumivel",
            "zonas": [],
            "equipado": False,
            "quantidade": quantidade_item(heroi, item_id),
            "consumivel": True,
            "tipo": item["tipo"],
            "stamina": item["stamina"] if "stamina" in item else None,
            "fome": item["fome"] if "fome" in item else None,
        })
    return lista


def luta_publica(heroi):
    luta = heroi.get("luta")
    if not luta:
        return None
    return {
        "id": luta["id"],
        "nome": luta["nome"],
        "forca": luta["forca"],
        "destreza": luta["destreza"],
        "hp": luta["pv"],
        "hp_max": luta["pv_max"],
        "acerto": int(round(100 * probabilidade_acerto(heroi["destreza"], luta["destreza"]))),
        "fuga": int(round(100 * probabilidade_fuga(heroi["destreza"], luta["destreza"]))),
    }


def estado_publico(heroi):
    if heroi is None:
        return None
    ocupado = bool(heroi["ocupado_tipo"])
    pv_max = pv_maximo(heroi["constituicao"])
    return {
        "nome": heroi["nome"],
        "pv": heroi["pv"],
        "pv_max": pv_max,
        "pv_em": heroi.get("pv_em") or 0,
        "stamina": round(heroi["stamina"], 2),
        "stamina_max": heroi.get("stamina_max") or STAMINA_MAX,
        "stamina_em": heroi["stamina_em"],
        "stamina_regen": (
            float(heroi.get("stamina_taxa") or 0.0)
            if a_gastar_stamina(heroi)
            else STAMINA_POR_SEGUNDO
        ),
        "fome": round(float(heroi.get("fome") or 0), 2),
        "fome_max": FOME_MAX,
        "fome_em": heroi.get("fome_em") or 0,
        "fome_taxa": taxas_corpo(heroi)[2],
        "pv_regen": taxas_corpo(heroi)[0],
        "pv_fome": HP_FOME_POR_SEGUNDO,
        "treinos": [
            {
                "id": treino["id"],
                "nome": treino["nome"],
                "efeito": treino["efeito"],
                "ritmo": ritmo_treino(treino),
                "custo": treino["custo"],
                "segundos": treino["segundos"],
            }
            for treino in TREINOS
        ],
        "ouro": ouro_total(heroi),
        "sitios": [
            {
                "id": sitio["id"],
                "nome": sitio["nome"],
                "resumo": ", ".join(oficio["nome"] for oficio in sitio["oficios"]),
                "oficios": [
                    {
                        "id": oficio["id"],
                        "nome": oficio["nome"],
                        "bonus": oficio["bonus"],
                        "gasto": oficio["gasto"],
                        "recomendado": [
                            simbolo_stat(chave, oficio["recomendado"][chave])
                            for chave in ORDEM_STATS
                            if chave in oficio["recomendado"]
                        ],
                        "eficiencia": int(round(100 * eficiencia(heroi, oficio))),
                        "ritmo": ritmo_oficio(heroi, oficio),
                        "xp": xp_do_oficio(heroi, oficio["id"]),
                        "porque": porque_nao_chega(heroi, oficio),
                    }
                    for oficio in sitio["oficios"]
                ],
            }
            for sitio in SITIOS
        ],
        "mercado": [
            {
                "id": item["id"],
                "nome": item["nome"],
                "efeito": item["efeito"],
                "preco": item["preco"],
                "venda": preco_venda(item),
                "teu": item["id"] in heroi["itens"],
                "quantidade": quantidade_item(heroi, item["id"]),
                "pode": pode_comprar(heroi, item),
                "tipo": item["tipo"],
                "grupo": item.get("grupo") or item["slot"],
                "ganhos": dict(item.get("ganhos") or {}),
                "stamina": item["stamina"] if "stamina" in item else None,
                "fome": item["fome"] if "fome" in item else None,
            }
            for item in MERCADO
        ],
        "inventario": inventario_publico(heroi),
        "atributos": [
            {
                "id": chave,
                "nome": nome,
                "simbolo": SIMBOLOS[chave],
                "valor": heroi[chave],
            }
            for chave, nome in ATRIBUTOS
            if chave != "constituicao"
        ] + [{
            "id": "armadura",
            "nome": "Armadura",
            "simbolo": SIMBOLOS["armadura"],
            "valor": heroi.get("armadura") or 0,
        }],
        "ocupado_tipo": heroi["ocupado_tipo"],
        "ocupado_alvo": heroi["ocupado_alvo"],
        "ocupado_ate": heroi["ocupado_ate"],
        "ocupado_total": heroi["ocupado_total"],
        "inconsciente_ate": float(heroi.get("inconsciente_ate") or 0),
        "pode_treinar": not ocupado and not heroi.get("luta") and heroi["stamina"] > 0 and not inconsciente(heroi),
        "pode_lutar": not ocupado and not heroi.get("luta") and heroi["pv"] > 0 and not inconsciente(heroi),
        "pode_agir": bool(heroi.get("luta")) and not ocupado and heroi["pv"] > 0 and heroi["stamina"] >= TURNO_STAMINA,
        "turno_stamina": TURNO_STAMINA,
        "luta": luta_publica(heroi),
        "oponentes": lista_oponentes(heroi),
        "pode_descansar": not ocupado and not heroi.get("luta") and heroi["pv"] < pv_max,
        "combate": heroi["combate"],
        "notas": list(reversed(heroi["notas"])),
    }


def ligar():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = ligar()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS heroi (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            nome TEXT NOT NULL,
            nivel INTEGER NOT NULL,
            xp INTEGER NOT NULL,
            forca REAL NOT NULL,
            destreza REAL NOT NULL,
            constituicao REAL NOT NULL,
            inteligencia REAL NOT NULL DEFAULT 10,
            pv REAL NOT NULL,
            ouro INTEGER NOT NULL,
            ocupado_ate REAL NOT NULL DEFAULT 0,
            ocupado_total REAL NOT NULL DEFAULT 0,
            ocupado_tipo TEXT NOT NULL DEFAULT '',
            ocupado_alvo TEXT NOT NULL DEFAULT '',
            combate TEXT NOT NULL DEFAULT '[]',
            notas TEXT NOT NULL DEFAULT '[]',
            stamina REAL NOT NULL DEFAULT 100,
            stamina_em REAL NOT NULL DEFAULT 0,
            stamina_max REAL NOT NULL DEFAULT 100,
            stamina_taxa REAL NOT NULL DEFAULT 0,
            modelo INTEGER NOT NULL DEFAULT 2
        )
        """
    )
    colunas = {linha[1] for linha in conn.execute("PRAGMA table_info(heroi)")}
    if "stamina" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN stamina REAL NOT NULL DEFAULT 100")
    if "stamina_em" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN stamina_em REAL NOT NULL DEFAULT 0")
    if "stamina_max" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN stamina_max REAL NOT NULL DEFAULT 100")
    if "stamina_taxa" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN stamina_taxa REAL NOT NULL DEFAULT 0")
    if "modelo" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN modelo INTEGER NOT NULL DEFAULT 1")
    for linha_heroi in conn.execute("SELECT id, forca FROM heroi WHERE modelo = 1"):
        conn.execute(
            "UPDATE heroi SET forca = ?, modelo = 2 WHERE id = ?",
            (dano_do_atributo_antigo(linha_heroi["forca"]), linha_heroi["id"]),
        )
    if conn.execute("SELECT name FROM sqlite_master WHERE name = 'heroi_antigo'").fetchone():
        if conn.execute("SELECT COUNT(*) FROM heroi").fetchone()[0] == 0:
            origem = {linha[1] for linha in conn.execute("PRAGMA table_info(heroi_antigo)")}
            destino = [linha[1] for linha in conn.execute("PRAGMA table_info(heroi)")]
            comuns = [nome for nome in destino if nome in origem]
            lista = ", ".join(comuns)
            conn.execute(f"INSERT INTO heroi ({lista}) SELECT {lista} FROM heroi_antigo")
        conn.execute("DROP TABLE heroi_antigo")
    tipos = {linha[1]: (linha[2] or "").upper() for linha in conn.execute("PRAGMA table_info(heroi)")}
    if tipos.get("forca") != "REAL":
        nomes = [linha[1] for linha in conn.execute("PRAGMA table_info(heroi)")]
        conn.execute("ALTER TABLE heroi RENAME TO heroi_migra")
        conn.execute(
            """
            CREATE TABLE heroi (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                nome TEXT NOT NULL,
                nivel INTEGER NOT NULL,
                xp INTEGER NOT NULL,
                forca REAL NOT NULL,
                destreza REAL NOT NULL,
                constituicao REAL NOT NULL,
                inteligencia REAL NOT NULL DEFAULT 10,
                pv REAL NOT NULL,
                ouro INTEGER NOT NULL,
                ocupado_ate REAL NOT NULL DEFAULT 0,
                ocupado_total REAL NOT NULL DEFAULT 0,
                ocupado_tipo TEXT NOT NULL DEFAULT '',
                ocupado_alvo TEXT NOT NULL DEFAULT '',
                combate TEXT NOT NULL DEFAULT '[]',
                notas TEXT NOT NULL DEFAULT '[]',
                stamina REAL NOT NULL DEFAULT 100,
                stamina_em REAL NOT NULL DEFAULT 0,
                stamina_max REAL NOT NULL DEFAULT 100,
                stamina_taxa REAL NOT NULL DEFAULT 0,
                modelo INTEGER NOT NULL DEFAULT 2
            )
            """
        )
        lista = ", ".join(nomes)
        conn.execute(f"INSERT INTO heroi ({lista}) SELECT {lista} FROM heroi_migra")
        conn.execute("DROP TABLE heroi_migra")
    colunas = {linha[1] for linha in conn.execute("PRAGMA table_info(heroi)")}
    if "itens" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN itens TEXT NOT NULL DEFAULT '[]'")
    if "armadura" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN armadura REAL NOT NULL DEFAULT 0")
    if "ouro_frac" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN ouro_frac REAL NOT NULL DEFAULT 0")
    if "pv_em" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN pv_em REAL NOT NULL DEFAULT 0")
    if "equipados" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN equipados TEXT NOT NULL DEFAULT '[]'")
        # O bónus destas peças já está nos stats. Ficam equipadas para não contar outra vez.
        conn.execute("UPDATE heroi SET equipados = itens")
    if "luta" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN luta TEXT NOT NULL DEFAULT ''")
    if "inteligencia" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN inteligencia REAL NOT NULL DEFAULT 10")
    if "inconsciente_ate" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN inconsciente_ate REAL NOT NULL DEFAULT 0")
    if "stamina_inicio" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN stamina_inicio REAL")
    if "oficios_xp" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN oficios_xp TEXT NOT NULL DEFAULT '{}'")
    if "fome" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN fome REAL NOT NULL DEFAULT 100")
    if "fome_em" not in colunas:
        conn.execute("ALTER TABLE heroi ADD COLUMN fome_em REAL NOT NULL DEFAULT 0")
    conn.commit()
    conn.close()


def ler_heroi(conn):
    row = conn.execute("SELECT * FROM heroi WHERE id = 1").fetchone()
    if row is None:
        return None
    heroi = dict(row)
    heroi["combate"] = json.loads(heroi["combate"])
    heroi["notas"] = json.loads(heroi["notas"])
    heroi["itens"] = json.loads(heroi.get("itens") or "[]")
    heroi["equipados"] = json.loads(heroi.get("equipados") or "[]")
    normalizar_equipados(heroi)
    heroi["armadura"] = float(heroi.get("armadura") or 0)
    heroi["ouro_frac"] = float(heroi.get("ouro_frac") or 0)
    heroi["pv_em"] = float(heroi.get("pv_em") or 0)
    bruto = heroi.get("luta") or ""
    heroi["luta"] = json.loads(bruto) if bruto else None
    heroi["inteligencia"] = float(heroi.get("inteligencia") if heroi.get("inteligencia") is not None else ATRIBUTO_INICIAL)
    heroi["inconsciente_ate"] = float(heroi.get("inconsciente_ate") or 0)
    if heroi.get("stamina_inicio") is not None:
        heroi["stamina_inicio"] = float(heroi["stamina_inicio"])
    bruto_xp = heroi.get("oficios_xp") or "{}"
    heroi["oficios_xp"] = json.loads(bruto_xp) if isinstance(bruto_xp, str) else dict(bruto_xp)
    heroi["fome"] = float(heroi.get("fome") if heroi.get("fome") is not None else FOME_MAX)
    heroi["fome_em"] = float(heroi.get("fome_em") or 0)
    return heroi


def gravar(conn, heroi):
    conn.execute(
        """
        UPDATE heroi SET
            nome = ?, nivel = ?, xp = ?, forca = ?, destreza = ?, constituicao = ?, inteligencia = ?,
            pv = ?, ouro = ?, ocupado_ate = ?, ocupado_total = ?, ocupado_tipo = ?,
            ocupado_alvo = ?, combate = ?, notas = ?, stamina = ?, stamina_em = ?,
            stamina_max = ?, stamina_taxa = ?, itens = ?, armadura = ?, ouro_frac = ?, pv_em = ?,
            equipados = ?, luta = ?, modelo = ?, inconsciente_ate = ?, stamina_inicio = ?,
            oficios_xp = ?, fome = ?, fome_em = ?
        WHERE id = 1
        """,
        (
            heroi["nome"], heroi["nivel"], heroi["xp"], heroi["forca"], heroi["destreza"],
            heroi["constituicao"], heroi.get("inteligencia") if heroi.get("inteligencia") is not None else ATRIBUTO_INICIAL,
            heroi["pv"], heroi["ouro"], heroi["ocupado_ate"],
            heroi["ocupado_total"], heroi["ocupado_tipo"], heroi["ocupado_alvo"],
            json.dumps(heroi["combate"], ensure_ascii=False),
            json.dumps(heroi["notas"], ensure_ascii=False),
            heroi["stamina"], heroi["stamina_em"], heroi.get("stamina_max") or STAMINA_MAX,
            heroi.get("stamina_taxa") or 0.0,
            json.dumps(heroi.get("itens") or [], ensure_ascii=False),
            heroi.get("armadura") or 0,
            heroi.get("ouro_frac") or 0,
            heroi.get("pv_em") or 0,
            json.dumps(heroi.get("equipados") or [], ensure_ascii=False),
            json.dumps(heroi["luta"], ensure_ascii=False) if heroi.get("luta") else "",
            int(heroi.get("modelo") or 2),
            float(heroi.get("inconsciente_ate") or 0),
            heroi.get("stamina_inicio"),
            json.dumps(heroi.get("oficios_xp") or {}, ensure_ascii=False),
            float(heroi.get("fome") if heroi.get("fome") is not None else FOME_MAX),
            float(heroi.get("fome_em") or 0),
        ),
    )


def migrar_catalogo(heroi):
    """Troca o equipamento antigo pelo catálogo novo, uma vez."""
    if int(heroi.get("modelo") or 2) >= 3:
        return
    for entrada in list(heroi.get("equipados") or []):
        item_id = entrada["id"] if isinstance(entrada, dict) else entrada
        antigo = GANHOS_ANTIGOS.get(item_id)
        if antigo:
            retirar_ganhos(heroi, antigo)
        novo = MERCADO_POR_ID.get(item_id)
        if novo and novo.get("tipo") == "unico":
            aplicar_ganhos(heroi, novo["ganhos"])
        else:
            heroi["equipados"] = [
                atual for atual in heroi["equipados"]
                if (atual["id"] if isinstance(atual, dict) else atual) != item_id
            ]
    saidos = []
    for item_id in list(heroi.get("itens") or []):
        item = MERCADO_POR_ID.get(item_id)
        if item is not None and item.get("tipo") == "unico":
            continue
        heroi["itens"] = [atual for atual in heroi["itens"] if atual != item_id]
        if item_id in PRECO_ANTIGO:
            valor = PRECO_ANTIGO[item_id] // 2
            definir_ouro(heroi, ouro_total(heroi) + valor)
            saidos.append(item_id)
    if saidos:
        heroi["notas"].append("O equipamento mudou. Recebeste " + texto_numero(sum(PRECO_ANTIGO[item_id] // 2 for item_id in saidos)) + " 💰 pelas peças que saíram.")
        heroi["notas"] = heroi["notas"][-20:]
    heroi["modelo"] = 3


def migrar_consumiveis(heroi):
    """Tira os consumíveis antigos e devolve metade do preço."""
    if int(heroi.get("modelo") or 2) >= 4:
        return
    restantes = []
    total = 0
    saiu = 0
    for item_id in heroi.get("itens") or []:
        if item_id in PRECO_CONSUMIVEL_ANTIGO:
            total += PRECO_CONSUMIVEL_ANTIGO[item_id] // 2
            saiu += 1
        else:
            restantes.append(item_id)
    heroi["itens"] = restantes
    if saiu:
        definir_ouro(heroi, ouro_total(heroi) + total)
        heroi["notas"].append(
            "Os consumíveis mudaram. Recebeste " + texto_numero(total) + " 💰 pelos que saíram."
        )
        heroi["notas"] = heroi["notas"][-20:]
    heroi["modelo"] = 4


def carregar(conn):
    heroi = ler_heroi(conn)
    if heroi is None:
        return None
    normalizar_equipados(heroi)
    migrar_catalogo(heroi)
    migrar_consumiveis(heroi)
    agora = time.time()
    if heroi["ocupado_tipo"] == "profissao":
        profissao = PROFISSOES_POR_ID.get(heroi["ocupado_alvo"])
        if profissao:
            heroi["stamina_taxa"] = -profissao["gasto"]
        else:
            fechar_profissao(heroi, agora, "Acabou o")
    marcar_stamina_inicio(heroi, agora)
    sincronizar_corpo(heroi, agora)
    esgotou = heroi.pop("_esgotou_em", None)
    if esgotou is not None:
        acabar_por_stamina(heroi, esgotou)
        sincronizar_corpo(heroi, agora)
    concluir(heroi, agora)
    gravar(conn, heroi)
    return heroi


def pode_comprar(heroi, item):
    return ouro_total(heroi) >= item["preco"]


def preco_venda(item):
    """O mercado fica com metade. Consumíveis não se vendem."""
    if item["tipo"] != "unico":
        return 0
    return item["preco"] // 2


def vender_item(heroi, item):
    """Tira a peça, mesmo equipada, e paga metade do preço."""
    if item["tipo"] != "unico":
        return "Isso não se vende."
    normalizar_equipados(heroi)
    if quantidade_item(heroi, item["id"]) <= 0:
        return "Não tens isso."
    if len(copias_equipadas(heroi, item["id"])) >= quantidade_item(heroi, item["id"]):
        guardar_item(heroi, item)
    heroi["itens"].remove(item["id"])
    valor = preco_venda(item)
    definir_ouro(heroi, ouro_total(heroi) + valor)
    heroi["notas"].append(f"Vendeste {item['compra']}. +{texto_numero(valor)} ouro.")
    heroi["notas"] = heroi["notas"][-20:]
    return ""


def comprar_item(heroi, item):
    """Gasta o ouro e guarda o item. Devolve uma mensagem de erro, ou vazio."""
    if ouro_total(heroi) < item["preco"]:
        return "Não tens ouro que chegue."
    heroi["itens"].append(item["id"])
    definir_ouro(heroi, ouro_total(heroi) - item["preco"])
    heroi["notas"].append(f"Compraste {item['compra']}.")
    heroi["notas"] = heroi["notas"][-20:]
    return ""


def texto_efeito_consumo(stamina, fome):
    partes = []
    if abs(stamina) >= 0.05:
        partes.append(("+" if stamina > 0 else "") + texto_numero(stamina) + " ⚡")
    if abs(fome) >= 0.05:
        partes.append(("+" if fome > 0 else "") + texto_numero(fome) + " 🍖")
    return " ".join(partes)


def usar_item(heroi, item):
    """Toma um consumível do inventário. Devolve uma mensagem de erro, ou vazio."""
    if item.get("tipo") == "unico":
        return "Isso não se toma."
    if quantidade_item(heroi, item["id"]) <= 0:
        return "Não tens isso."
    if item.get("tipo") != "comida":
        return "Isso não se toma."
    ganho_stamina = float(item.get("stamina") or 0)
    ganho_fome = float(item.get("fome") or 0)
    teto = float(heroi.get("stamina_max") or STAMINA_MAX)
    stamina_cheia = float(heroi["stamina"]) >= teto - 0.05
    fome_cheia = float(heroi.get("fome") or 0) >= FOME_MAX - 0.05
    if ganho_stamina > 0 and ganho_fome <= 0 and stamina_cheia:
        return "Já tens a ⚡ cheia."
    if ganho_fome > 0 and fome_cheia:
        return "Já tens a 🍖 cheia."
    antes = float(heroi["stamina"])
    heroi["stamina"] = min(teto, max(0.0, antes + ganho_stamina))
    mudanca_stamina = round(heroi["stamina"] - antes, 3)
    if mudanca_stamina > 0:
        cobrar_recuperacao(heroi, mudanca_stamina)
    mudanca_fome = 0.0
    if ganho_fome:
        antes_fome = float(heroi.get("fome") or 0)
        heroi["fome"] = round(min(FOME_MAX, max(0.0, antes_fome + ganho_fome)), 3)
        heroi["fome_em"] = time.time()
        mudanca_fome = round(heroi["fome"] - antes_fome, 3)
    efeito = texto_efeito_consumo(mudanca_stamina, mudanca_fome)
    nota = f"Tomaste {item['compra']}."
    if efeito:
        nota = f"{nota} {efeito}."
    heroi["itens"].remove(item["id"])
    heroi["notas"].append(nota)
    heroi["notas"] = heroi["notas"][-20:]
    return ""


def guardar_item(heroi, item, copia=None):
    normalizar_equipados(heroi)
    equipadas = copias_equipadas(heroi, item["id"])
    if not equipadas:
        return
    if copia is None or copia < 0 or copia >= len(equipadas):
        alvo = equipadas[0]
    else:
        alvo = equipadas[copia]
    retirar_ganhos(heroi, item["ganhos"])
    heroi["equipados"].remove(alvo)


def retirar_equipado(heroi, entrada):
    item = MERCADO_POR_ID.get(entrada.get("id"))
    if item:
        retirar_ganhos(heroi, item["ganhos"])
    if entrada in heroi["equipados"]:
        heroi["equipados"].remove(entrada)


def slots_ocupados(heroi):
    ocupados = set()
    for entrada in heroi.get("equipados") or []:
        ocupados.update(slots_equipados(entrada))
    return ocupados


def destino_equipar(heroi, item):
    ocupados = slots_ocupados(heroi)
    if uma_mao(item):
        if "arma" not in ocupados:
            return "arma"
        if "escudo" not in ocupados:
            return "escudo"
        return "arma"
    if item.get("slot") == "escudo":
        return "escudo"
    return item["slot"]


def equipar_item(heroi, item, guardar=False, copia=0):
    """Equipa uma cópia livre, ou guarda a cópia indicada. Uma arma de uma mão pode ir para a outra mão."""
    normalizar_equipados(heroi)
    if item.get("tipo") != "unico":
        return "Isso não se equipa."
    if quantidade_item(heroi, item["id"]) <= 0:
        return "Não tens isso."
    if guardar:
        if not copias_equipadas(heroi, item["id"]):
            return "Não tens isso equipado."
        guardar_item(heroi, item, copia)
        heroi["notas"].append(f"Guardaste {item['compra']}.")
        heroi["notas"] = heroi["notas"][-20:]
        return ""
    if len(copias_equipadas(heroi, item["id"])) >= quantidade_item(heroi, item["id"]):
        return "Já tens isso equipado."
    destino = destino_equipar(heroi, item)
    if item.get("slots"):
        ocupados = set(item["slots"])
    else:
        ocupados = {destino}
    outros = []
    for entrada in list(heroi["equipados"]):
        if ocupados.intersection(slots_equipados(entrada)):
            candidato = MERCADO_POR_ID.get(entrada["id"])
            if candidato:
                outros.append(candidato)
                retirar_equipado(heroi, entrada)
    aplicar_ganhos(heroi, item["ganhos"])
    heroi["equipados"].append({"id": item["id"], "slot": destino})
    nota = f"Equipaste {item['compra']}."
    if outros:
        guardados = " ".join(f"Guardaste {outro['compra']}." for outro in outros)
        nota = f"{guardados} {nota}"
    heroi["notas"].append(nota)
    heroi["notas"] = heroi["notas"][-20:]
    return ""


def responder(heroi, erro="", status=200):
    return jsonify({"heroi": estado_publico(heroi), "erro": erro, "agora": time.time()}), status


def com_heroi(fn):
    with LOCK:
        conn = ligar()
        try:
            heroi = carregar(conn)
            resposta = fn(conn, heroi)
            conn.commit()
            return resposta
        finally:
            conn.close()


@app.get("/")
def index():
    resposta = make_response(render_template("index.html"))
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


@app.get("/api/estado")
def estado():
    return com_heroi(lambda conn, heroi: responder(heroi))


@app.post("/api/criar")
def criar():
    def fazer(conn, heroi):
        if heroi is not None:
            return responder(heroi, "Já tens um herói.", 400)
        dados = request.get_json(silent=True) or {}
        nome = re.sub(r"\s+", " ", str(dados.get("nome") or "")).strip()
        if not NOME_RE.fullmatch(nome):
            return responder(None, "O nome tem de ter entre 2 e 24 letras.", 400)
        pv = pv_maximo(ATRIBUTO_INICIAL)
        conn.execute(
            """
            INSERT INTO heroi (
                id, nome, nivel, xp, forca, destreza, constituicao, inteligencia, pv, ouro,
                ocupado_ate, ocupado_total, ocupado_tipo, ocupado_alvo, combate, notas,
                stamina, stamina_em, stamina_max, modelo
            ) VALUES (1, ?, 1, 0, ?, ?, ?, ?, ?, ?, 0, 0, '', '', '[]', '[]', ?, ?, ?, 4)
            """,
            (
                nome, DANO_INICIAL, ATRIBUTO_INICIAL, ATRIBUTO_INICIAL, ATRIBUTO_INICIAL, pv, OURO_INICIAL,
                STAMINA_MAX, time.time(), STAMINA_MAX,
            ),
        )
        return responder(carregar(conn))

    return com_heroi(fazer)


@app.post("/api/profissao")
def api_profissao():
    def fazer(conn, heroi):
        if heroi is None:
            return responder(None, "Ainda não há herói.", 400)
        if heroi["ocupado_tipo"]:
            return responder(heroi, "Já estás ocupado.", 400)
        if heroi.get("luta"):
            return responder(heroi, "Estás numa luta.", 400)
        if inconsciente(heroi):
            return responder(heroi, "Estás inconsciente. Não podes trabalhar.", 400)
        if heroi["stamina"] <= 0:
            return responder(heroi, "Não tens ⚡. Não podes trabalhar.", 400)
        dados = request.get_json(silent=True) or {}
        profissao = PROFISSOES_POR_ID.get(dados.get("profissao"))
        if profissao is None:
            return responder(heroi, "Ofício desconhecido.", 400)
        porque = porque_nao_chega(heroi, profissao)
        if porque:
            return responder(heroi, porque, 400)
        heroi["ocupado_tipo"] = "profissao"
        heroi["ocupado_alvo"] = profissao["id"]
        heroi["ocupado_total"] = 0
        heroi["ocupado_ate"] = time.time()
        heroi["stamina_taxa"] = -profissao["gasto"]
        heroi["stamina_inicio"] = float(heroi["stamina"])
        gravar(conn, heroi)
        return responder(heroi)

    return com_heroi(fazer)


@app.post("/api/parar-profissao")
def parar_profissao():
    def fazer(conn, heroi):
        if heroi is None:
            return responder(None, "Ainda não há herói.", 400)
        if heroi["ocupado_tipo"] != "profissao":
            return responder(heroi, "Não estás num ofício.", 400)
        fechar_profissao(heroi, time.time(), "Cancelaste o")
        gravar(conn, heroi)
        return responder(heroi)

    return com_heroi(fazer)


@app.post("/api/treinar")
def treinar():
    def fazer(conn, heroi):
        if heroi is None:
            return responder(None, "Ainda não há herói.", 400)
        if heroi["ocupado_tipo"]:
            return responder(heroi, "Já estás ocupado.", 400)
        if heroi.get("luta"):
            return responder(heroi, "Estás numa luta.", 400)
        if inconsciente(heroi):
            return responder(heroi, "Estás inconsciente. Não podes treinar.", 400)
        dados = request.get_json(silent=True) or {}
        treino = TREINOS_POR_ID.get(dados.get("treino"))
        if treino is None:
            return responder(heroi, "Treino desconhecido.", 400)
        if heroi["stamina"] <= 0:
            return responder(heroi, "Não tens ⚡. Não podes treinar.", 400)
        heroi["ocupado_tipo"] = "treino"
        heroi["ocupado_alvo"] = treino["id"]
        heroi["ocupado_total"] = 0
        heroi["ocupado_ate"] = time.time()
        heroi["stamina_taxa"] = -treino["gasto"]
        heroi["stamina_inicio"] = float(heroi["stamina"])
        gravar(conn, heroi)
        return responder(heroi)

    return com_heroi(fazer)


@app.post("/api/cancelar")
def cancelar():
    def fazer(conn, heroi):
        if heroi is None:
            return responder(None, "Ainda não há herói.", 400)
        if heroi["ocupado_tipo"] != "treino":
            return responder(heroi, "Não estás a treinar.", 400)
        treino = TREINOS_POR_ID.get(heroi["ocupado_alvo"])
        nome = treino["nome"] if treino else "treino"
        segundos = duracao_treino(heroi, time.time())
        # Treinos antigos já tinham descontado o custo todo no início.
        if treino and not heroi.get("stamina_taxa") and heroi["ocupado_total"]:
            restante = max(0.0, heroi["ocupado_ate"] - time.time())
            heroi["stamina"] = min(
                float(heroi.get("stamina_max") or STAMINA_MAX),
                heroi["stamina"] + treino["custo"] * (restante / heroi["ocupado_total"]),
            )
        descricao = ""
        if treino:
            parciais = ganhos_do_treino(heroi, treino)
            aplicar_ganhos(heroi, parciais)
            descricao = descrever_ganhos(parciais)
        heroi["ocupado_tipo"] = ""
        heroi["ocupado_alvo"] = ""
        heroi["ocupado_ate"] = 0
        heroi["ocupado_total"] = 0
        heroi["stamina_taxa"] = 0.0
        nota = f"Cancelaste o {nome}. Treinaste {texto_duracao(segundos)}."
        if descricao:
            nota = f"{nota} {descricao}."
        heroi["notas"].append(com_stamina_max(com_stamina_gasta(nota, heroi), heroi, parciais if treino else None))
        heroi["notas"] = heroi["notas"][-20:]
        gravar(conn, heroi)
        return responder(heroi)

    return com_heroi(fazer)


@app.post("/api/descansar")
def descansar():
    def fazer(conn, heroi):
        if heroi is None:
            return responder(None, "Ainda não há herói.", 400)
        if heroi["ocupado_tipo"]:
            return responder(heroi, "Já estás ocupado.", 400)
        if heroi.get("luta"):
            return responder(heroi, "Estás numa luta.", 400)
        if heroi["pv"] >= pv_maximo(heroi["constituicao"]):
            return responder(heroi, "Já estás com o HP no máximo.", 400)
        heroi["ocupado_tipo"] = "descanso"
        heroi["ocupado_alvo"] = ""
        heroi["ocupado_total"] = DESCANSO_SEGUNDOS
        heroi["ocupado_ate"] = time.time() + DESCANSO_SEGUNDOS
        gravar(conn, heroi)
        return responder(heroi)

    return com_heroi(fazer)


@app.post("/api/lutar")
def api_lutar():
    def fazer(conn, heroi):
        if heroi is None:
            return responder(None, "Ainda não há herói.", 400)
        if heroi["ocupado_tipo"]:
            return responder(heroi, "Já estás ocupado.", 400)
        if heroi.get("luta"):
            return responder(heroi, "Já estás numa luta.", 400)
        if inconsciente(heroi) or heroi["pv"] <= 0:
            return responder(heroi, "Estás inconsciente. Não podes lutar.", 400)
        dados = request.get_json(silent=True) or {}
        oponente = OPONENTES_POR_ID.get(dados.get("oponente"))
        if oponente is None or oponente["nome"].lower() == heroi["nome"].lower():
            return responder(heroi, "Escolhe um adversário.", 400)
        iniciar_luta(heroi, oponente)
        gravar(conn, heroi)
        return responder(heroi)

    return com_heroi(fazer)


@app.post("/api/sair-luta")
def sair_luta():
    def fazer(conn, heroi):
        if heroi is None:
            return responder(None, "Ainda não há herói.", 400)
        luta = heroi.get("luta")
        if not luta:
            return responder(heroi, "Não estás numa luta.", 400)
        fechar_luta(heroi, [], [com_stamina_gasta(f"Saíste da luta contra {luta['nome']}.", heroi, luta.get("stamina_gasta"))])
        gravar(conn, heroi)
        return responder(heroi)

    return com_heroi(fazer)


@app.post("/api/turno")
def api_turno():
    def fazer(conn, heroi):
        if heroi is None:
            return responder(None, "Ainda não há herói.", 400)
        if not heroi.get("luta"):
            return responder(heroi, "Não estás numa luta.", 400)
        if heroi["pv"] <= 0:
            return responder(heroi, "Estás inconsciente. Descansa para voltar a lutar.", 400)
        dados = request.get_json(silent=True) or {}
        acao = dados.get("acao")
        if acao not in ("atacar", "fugir"):
            return responder(heroi, "Escolhe atacar ou fugir.", 400)
        erro = gastar_turno(heroi)
        if erro:
            return responder(heroi, erro, 400)
        if acao == "atacar":
            turno_atacar(heroi)
        else:
            turno_fugir(heroi)
        gravar(conn, heroi)
        return responder(heroi)

    return com_heroi(fazer)


@app.post("/api/equipar")
def equipar():
    def fazer(conn, heroi):
        if heroi is None:
            return responder(None, "Ainda não há herói.", 400)
        if inconsciente(heroi):
            return responder(heroi, "Estás inconsciente. Não podes mudar os itens.", 400)
        dados = request.get_json(silent=True) or {}
        item = MERCADO_POR_ID.get(dados.get("item"))
        if item is None:
            return responder(heroi, "Não tens isso.", 400)
        erro = equipar_item(heroi, item, bool(dados.get("guardar")), int(dados.get("copia") or 0))
        if erro:
            return responder(heroi, erro, 400)
        gravar(conn, heroi)
        return responder(heroi)

    return com_heroi(fazer)


@app.post("/api/vender")
def vender():
    def fazer(conn, heroi):
        if heroi is None:
            return responder(None, "Ainda não há herói.", 400)
        dados = request.get_json(silent=True) or {}
        item = MERCADO_POR_ID.get(dados.get("item"))
        if item is None:
            return responder(heroi, "Isso não se vende.", 400)
        erro = vender_item(heroi, item)
        if erro:
            return responder(heroi, erro, 400)
        gravar(conn, heroi)
        return responder(heroi)

    return com_heroi(fazer)


@app.post("/api/usar")
def usar():
    def fazer(conn, heroi):
        if heroi is None:
            return responder(None, "Ainda não há herói.", 400)
        if inconsciente(heroi):
            return responder(heroi, "Estás inconsciente. Não podes tomar nada.", 400)
        dados = request.get_json(silent=True) or {}
        item = MERCADO_POR_ID.get(dados.get("item"))
        if item is None:
            return responder(heroi, "Não tens isso.", 400)
        erro = usar_item(heroi, item)
        if erro:
            return responder(heroi, erro, 400)
        gravar(conn, heroi)
        return responder(heroi)

    return com_heroi(fazer)


@app.post("/api/comprar")
def comprar():
    def fazer(conn, heroi):
        if heroi is None:
            return responder(None, "Ainda não há herói.", 400)
        if inconsciente(heroi):
            return responder(heroi, "Estás inconsciente. Não podes comprar.", 400)
        dados = request.get_json(silent=True) or {}
        item = MERCADO_POR_ID.get(dados.get("item"))
        if item is None:
            return responder(heroi, "Isso não está à venda.", 400)
        erro = comprar_item(heroi, item)
        if erro:
            return responder(heroi, erro, 400)
        gravar(conn, heroi)
        return responder(heroi)

    return com_heroi(fazer)


@app.post("/api/reiniciar")
def reiniciar():
    def fazer(conn, heroi):
        conn.execute("DELETE FROM heroi WHERE id = 1")
        return responder(None)

    return com_heroi(fazer)


init_db()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5070, debug=True)
