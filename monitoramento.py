import os
import json
import re
import urllib.request
import urllib.parse
from decimal import Decimal
from html.parser import HTMLParser

URL = os.environ["SUPABASE_URL"].rstrip("/")
KEY = os.environ["SUPABASE_KEY"]

def request(url, data=None, headers=None):
    req = urllib.request.Request(
        url,
        data=json.dumps(data).encode() if data is not None else None,
        headers=headers or {}
    )
    with urllib.request.urlopen(req, timeout=25) as response:
        return json.load(response)

session = request(
    URL + "/auth/v1/token?grant_type=password",
    {
        "email": os.environ["SUPABASE_EMAIL"],
        "password": os.environ["SUPABASE_PASSWORD"]
    },
    {
        "apikey": KEY,
        "Content-Type": "application/json"
    }
)

headers = {
    "apikey": KEY,
    "Authorization": "Bearer " + session["access_token"],
    "Content-Type": "application/json"
}

def database(path, data=None):
    return request(
        URL + "/rest/v1/" + path,
        data,
        headers
    )

class ProductParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.buffer = []
        self.objects = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("type") == "application/ld+json":
            self.active = True
            self.buffer = []

    def handle_data(self, data):
        if self.active:
            self.buffer.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.active:
            self.active = False
            try:
                self.objects.append(json.loads("".join(self.buffer)))
            except ValueError:
                pass

def walk(obj):
    if isinstance(obj, dict):
        yield obj
        for value in obj.values():
            yield from walk(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from walk(value)

def pesquisar(link):
    host = urllib.parse.urlparse(link).hostname
    permitidos = (
        "farmrio.com.br",
        "kabum.com.br",
        "pichau.com.br",
        "terabyteshop.com.br",
        "mercadolivre.com.br",
        "amazon.com.br",
        "shopee.com.br"
    )

    if not host or not any(
        host == d or host.endswith("." + d)
        for d in permitidos
    ):
        raise ValueError("Loja ainda nao suportada")

    req = urllib.request.Request(
        link,
        headers={"User-Agent": "MeuRadarDeOfertas/1.0"}
    )

    with urllib.request.urlopen(req, timeout=25) as response:
        html = response.read(5000000).decode(
            "utf-8", errors="replace"
        )

    parser = ProductParser()
    parser.feed(html)

    resultados = []

    for obj in walk(parser.objects):
        tipo = obj.get("@type", "")
        if tipo != "Product" and not (
            isinstance(tipo, list) and "Product" in tipo
        ):
            continue

        ofertas = obj.get("offers", [])
        if isinstance(ofertas, dict):
            ofertas = [ofertas]

        for oferta in ofertas:
            if not isinstance(oferta, dict):
                continue

            if oferta.get("priceCurrency") != "BRL":
                continue

            try:
                preco = Decimal(str(oferta["price"]))
                if not preco.is_finite() or preco <= 0:
                    continue
            except Exception:
                continue

            estoque = str(
                oferta.get("availability", "")
            ).split("/")[-1]

            resultados.append({
                "preco": float(preco),
                "disponivel": (
                    True if estoque == "InStock"
                    else False if estoque == "OutOfStock"
                    else None
                )
            })

    if len(resultados) != 1:
        raise ValueError(
            "Preco ausente ou ofertas ambiguas"
        )

    return resultados[0]

produtos = database(
    "produtos?select=*&status=eq.monitorando"
)

print("Produtos monitorados:", len(produtos))

for produto in produtos:
    lojas = database(
        "lojas?select=*&ativo=eq.true&produto_id=eq."
        + produto["id"]
    )

    print("Produto:", produto["nome"])

    if not lojas:
        print("Aguardando descoberta de anuncios")
        continue

    for loja in lojas:
        try:
            resultado = pesquisar(loja["url"])

            registro = {
                "loja_id": loja["id"],
                "preco": resultado["preco"],
                "frete": None,
                "desconto": 0,
                "cupom_validado": False,
                "disponivel": resultado["disponivel"]
                    if not produto.get("tamanho")
                    and not produto.get("cor")
                    else None,
                "confirmado": False,
                "fonte": "Consulta automatica JSON-LD",
                "observacao": (
                    "Frete, variante e condicoes "
                    "de compra nao confirmados"
                )
            }

            database("historico_precos", registro)

            print(
                loja["nome"],
                "- Preco encontrado:",
                resultado["preco"]
            )

        except Exception as erro:
            print(
                loja["nome"],
                "- Consulta sem resultado:",
                type(erro).__name__,
str(erro) if isinstance(erro, ValueError) else ""
            )

print("Monitoramento finalizado.")
