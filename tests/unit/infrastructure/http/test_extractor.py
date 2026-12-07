"""Extracao de HTML (T-001.8).

Testes puros: nenhuma rede. O que importa aqui e a fronteira — o dominio nunca
deve receber tag, script ou link relativo.
"""

from __future__ import annotations

from geo_analyzer.infrastructure.http import extractor

PAGE = """
<!doctype html>
<html>
  <head>
    <title>  Guia de GEO  </title>
    <meta name="description" content="Como otimizar para motores generativos">
    <meta property="og:title" content="Guia de GEO (og)">
    <meta property="og:type" content="article">
    <meta property="twitter:card" content="summary">
    <script type="application/ld+json">
      {"@context":"https://schema.org","@type":"Article",
       "author":{"@type":"Person","name":"Alguem"}}
    </script>
  </head>
  <body>
    <nav><a href="/outra">Outra pagina</a></nav>
    <main>
      <h1>Guia de GEO</h1>
      <h2>Citacoes</h2>
      <p>Primeiro paragrafo com conteudo suficiente para contar.</p>
      <p>Curto</p>
      <ul><li>Item de lista razoavelmente longo</li><li>Outro item igualmente longo</li></ul>
      <blockquote>Citacao com tres palavras pelo menos</blockquote>
      <p>Veja <a href="https://exemplo.org/estudo">o estudo</a> e
         <a href="https://docs.site.com/api">o doc interno</a>.</p>
      <a href="#ancora">ancora</a>
      <a href="mailto:a@b.com">email</a>
      <a href="javascript:void(0)">js</a>
    </main>
    <script>console.log("ruido");</script>
    <style>.x{color:red}</style>
  </body>
</html>
"""


def test_extrai_titulo_meta_e_og() -> None:
    content = extractor.extract(PAGE, url="https://site.com/guia")

    assert content.title == "Guia de GEO"
    assert content.meta_description == "Como otimizar para motores generativos"
    assert content.og_tags == {"og:title": "Guia de GEO (og)", "og:type": "article"}
    assert "twitter:card" not in content.og_tags


def test_texto_nao_contem_script_nem_style() -> None:
    content = extractor.extract(PAGE, url="https://site.com/guia")

    assert "console.log" not in content.text
    assert "color:red" not in content.text
    assert "Primeiro paragrafo" in content.text


def test_paragrafos_curtos_sao_descartados() -> None:
    content = extractor.extract(PAGE, url="https://site.com/guia")

    assert any(p.startswith("Primeiro paragrafo") for p in content.paragraphs)
    assert "Curto" not in content.paragraphs


def test_headings_em_ordem_de_nivel() -> None:
    content = extractor.extract(PAGE, url="https://site.com/guia")

    assert [(h.level, h.text) for h in content.headings] == [
        (1, "Guia de GEO"),
        (2, "Citacoes"),
    ]


def test_links_absolutizados_e_classificados() -> None:
    content = extractor.extract(PAGE, url="https://site.com/guia")
    hrefs = {link.href: link.is_external for link in content.links}

    assert hrefs["https://site.com/outra"] is False
    assert hrefs["https://exemplo.org/estudo"] is True
    # subdominio do proprio site conta como interno: mesmo dono, nao e citacao externa
    assert hrefs["https://docs.site.com/api"] is False


def test_links_nao_navegaveis_sao_ignorados() -> None:
    content = extractor.extract(PAGE, url="https://site.com/guia")
    hrefs = [link.href for link in content.links]

    assert not any(h.startswith(("mailto:", "tel:", "javascript:")) for h in hrefs)
    assert not any("#ancora" in h for h in hrefs)


def test_json_ld_le_tipos_aninhados() -> None:
    content = extractor.extract(PAGE, url="https://site.com/guia")

    assert content.json_ld_types == ("Article", "Person")


def test_json_ld_invalido_nao_quebra() -> None:
    html = '<html><head><script type="application/ld+json">{nao json}</script></head><body><p>texto qualquer aqui</p></body></html>'  # noqa: E501
    content = extractor.extract(html, url="https://site.com/")

    assert content.json_ld_types == ()


def test_conta_itens_de_lista() -> None:
    content = extractor.extract(PAGE, url="https://site.com/guia")

    assert content.list_items == 2


def test_sem_main_cai_para_body() -> None:
    html = "<html><body><h1>Titulo</h1><p>Paragrafo com algumas palavras aqui.</p></body></html>"
    content = extractor.extract(html, url="https://site.com/")

    assert "Paragrafo com algumas palavras" in content.text
    assert content.title == "Titulo"  # sem <title>, usa o h1


def test_titulo_cai_para_og_quando_nao_ha_title() -> None:
    html = (
        '<html><head><meta property="og:title" content="Do OG"></head>'
        "<body><p>corpo com texto</p></body></html>"
    )
    assert extractor.extract(html, url="https://site.com/").title == "Do OG"


def test_html_vazio_nao_levanta() -> None:
    content = extractor.extract("", url="https://site.com/")

    assert content.text == ""
    assert content.title is None
    assert content.word_count == 0
