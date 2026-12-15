"""Observabilidade: logs estruturados (SPEC-017) e tracing opcional (SPEC-019).

Pacote proprio, fora de `infrastructure`, porque o nucleo tambem o usa: o
contexto de log (`log_context`) e o span (`span`) sao chamados de dentro dos
casos de uso, e nenhum dos dois arrasta dependencia externa no import — o
OpenTelemetry e importado so quando `OTLP_ENDPOINT` esta definido, e a ausencia
dele e um no-op de verdade (CA-019.2).
"""
