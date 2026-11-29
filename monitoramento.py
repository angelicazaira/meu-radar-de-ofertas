import os
import json
import re
import urllib.request
from decimal import Decimal
from datetime import datetime, timezone
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright

URL = os.environ["SUPABASE_URL"].rstrip("/")
KEY = os.environ["SUPABASE_KEY"]

def request(url, data=None, headers=None, method=None):
    req = urllib.request.Request(
        url,
        data=json.dumps(data).encode()
        if data is not None else None,
        headers=headers or {},
        method=method
    )
    with urllib.request.urlopen(req, timeout=30) as resposta:
        conteudo = resposta.read()
        return json.loads(conteudo) if conteudo else None

sessao = request(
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
    "Authorization": "Bearer " + sessao["access_token"],
    "Content-Type": "application/json"
}

def database(path, data=None, method=None):
    return request(
        URL + "/rest/v1/" + path,
        data,
        headers,
        method
    )

def agora():
    return datetime.now(timezone.utc).isoformat()

def pesquisar_farm(browser, produto, link):
    host = urlparse(link).hostname

    if host not in ("farmrio.com.br", "www.farmrio.com.br"):
        raise ValueError("Dominio nao suportado")

    page = browser.new_page(locale="pt-BR")

    try:
        resposta = page.goto(
            link,
            wait_until="domcontentloaded",
            timeout=60000
        )

        if not resposta or resposta.status != 200:
            raise ValueError("Pagina indisponivel")

        page.wait_for_timeout(8000)

        if urlparse(page.url).hostname not in (
            "farmrio.com.br", "www.farmrio.com.br"
        ):
            raise ValueError("Redirecionamento inesperado")

        texto = page.locator("body").inner_text(
            timeout=15000
        )

        texto = texto.replace("\xa0", " ")

        referencia = re.search(
            r"ref\s+372396[_-]59462\b",
            texto,
            re.IGNORECASE
        )

        if not referencia:
            raise ValueError("Referencia nao confirmada")

        trecho = texto[referencia.end():]
        linhas = [
            linha.strip()
            for linha in trecho.splitlines()
            if linha.strip()
        ]

        if not linhas or (
            "flor de palma" not in linhas[0].lower()
        ):
            raise ValueError("Produto nao confirmado")

        precos = []

        for linha in linhas[1:5]:
            if re.fullmatch(
                r"R\$\s*[\d.]+(?:,\d{2})?",
                linha
            ):
                valor = linha.replace("R$", "").strip()
                valor = valor.replace(".", "")
                valor = valor.replace(",", ".")
                precos.append(Decimal(valor))
            else:
                break

        if not precos or len(precos) > 2:
            raise ValueError("Preco ambiguo")

        preco = min(precos)

        if preco <= 0:
            raise ValueError("Preco invalido")

        disponivel = None

        print("Referencia confirmada: 372396-59462")
        print("Preco encontrado:", preco)
        print("Tamanho desejado:", produto.get("tamanho"))
        print("Estoque por tamanho: pendente de validacao")

        return {
            "preco": float(preco),
            "disponivel": disponivel,
            "confirmado": False,
            "fonte": "FARM - Playwright",
            "observacao": (
                "Preco exibido na pagina. "
                "Estoque GG, frete e cupons nao confirmados."
            )
        }

    finally:
        page.close()

produtos = database(
    "produtos?select=*&status=eq.monitorando"
)

print("Produtos monitorados:", len(produtos))

sucessos = 0
falhas = 0

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)

    try:
        for produto in produtos:
            print("\nProduto:", produto["nome"])

            lojas = database(
                "lojas?select=*&ativo=eq.true&produto_id=eq."
                + produto["id"]
            )

            if not lojas:
                print("Aguardando descoberta de anuncios")
                continue

            for loja in lojas:
                try:
                    host = urlparse(loja["url"]).hostname

                    if host not in (
                        "farmrio.com.br",
                        "www.farmrio.com.br"
                    ):
                        print("Integracao ainda nao implementada")
                        continue

                    resultado = pesquisar_farm(
                        browser,
                        produto,
                        loja["url"]
                    )

                    registro = {
                        "loja_id": loja["id"],
                        "preco": resultado["preco"],
                        "frete": None,
                        "desconto": 0,
                        "cupom_validado": False,
                        "disponivel": resultado["disponivel"],
                        "confirmado": resultado["confirmado"],
                        "fonte": resultado["fonte"],
                        "observacao": resultado["observacao"]
                    }

                    database(
                        "historico_precos",
                        registro,
                        "POST"
                    )

                    database(
                        "produtos?id=eq." + produto["id"],
                        {"ultima_consulta": agora()},
                        "PATCH"
                    )

                    sucessos += 1

                    print("Preco gravado com sucesso!")
                    print("Meta:", produto["preco_alvo"])

                except Exception as erro:
                    falhas += 1
                    print(
                        "Falha na consulta:",
                        type(erro).__name__
                    )

                    if isinstance(erro, ValueError):
                        print(str(erro))

    finally:
        browser.close()

print("\nConsultas gravadas:", sucessos)
print("Falhas:", falhas)
print("Monitoramento finalizado.")

if falhas:
    raise SystemExit(1)
