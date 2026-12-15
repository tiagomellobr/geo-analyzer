"""As tools do servidor MCP, uma familia por arquivo (SPEC-023, SPEC-024).

Cada modulo exporta fabricas `build_*(ctx)` que devolvem a funcao assincrona
registrada no SDK. A fabrica existe para a tool receber o contexto (sessao,
settings, gateways) por fechamento em vez de por variavel global: o mesmo
servidor sobe por stdio e por HTTP, com contextos diferentes, e dois processos
nao podem disputar um unico modulo.

O catalogo que amarra nome, descricao e anotacao a cada fabrica esta em
`geo_analyzer.interface.mcp.catalog`.
"""
