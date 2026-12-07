"""T-001.3 / CA-001.2 — politica de URL e protecao SSRF."""

from __future__ import annotations

import pytest

from geo_analyzer.domain.errors import BlockedHost, MalformedUrl, UnsupportedScheme
from geo_analyzer.domain.url_policy import is_blocked_ip, normalize_url, validate_url

PUBLICO = ("93.184.216.34",)


class TestEsquema:
    @pytest.mark.parametrize("url", ["https://exemplo.com", "http://exemplo.com/a?b=1"])
    def test_http_e_https_aceitos(self, url: str) -> None:
        assert validate_url(url, resolved_ips=PUBLICO).host == "exemplo.com"

    @pytest.mark.parametrize(
        "url",
        [
            "file:///etc/passwd",
            "ftp://exemplo.com",
            "gopher://exemplo.com",
            "javascript:alert(1)",
            "data:text/html,<p>x</p>",
        ],
    )
    def test_outros_esquemas_rejeitados(self, url: str) -> None:
        with pytest.raises(UnsupportedScheme):
            validate_url(url, resolved_ips=PUBLICO)

    def test_sem_esquema_assume_https(self) -> None:
        assert validate_url("exemplo.com/a", resolved_ips=PUBLICO).scheme == "https"


class TestUrlMalformada:
    @pytest.mark.parametrize("url", ["", "   ", "https://", "http:///caminho", "https://#frag"])
    def test_rejeitada(self, url: str) -> None:
        with pytest.raises(MalformedUrl):
            validate_url(url, resolved_ips=PUBLICO)


class TestIpsBloqueados:
    @pytest.mark.parametrize(
        "ip",
        [
            "127.0.0.1",
            "127.1.2.3",
            "10.0.0.5",
            "172.16.0.1",
            "172.31.255.254",
            "192.168.1.1",
            "169.254.169.254",
            "0.0.0.0",
            "::1",
            "fc00::1",
            "fe80::1",
            "100.64.0.1",
            "224.0.0.1",
        ],
    )
    def test_ip_privado_ou_especial_e_bloqueado(self, ip: str) -> None:
        assert is_blocked_ip(ip) is True

    @pytest.mark.parametrize("ip", ["93.184.216.34", "8.8.8.8", "172.32.0.1", "2606:2800:220::1"])
    def test_ip_publico_e_liberado(self, ip: str) -> None:
        assert is_blocked_ip(ip) is False

    def test_ip_invalido_e_tratado_como_bloqueado(self) -> None:
        assert is_blocked_ip("nao-e-um-ip") is True


class TestResolucaoDns:
    def test_host_que_resolve_para_ip_privado_e_rejeitado(self) -> None:
        """CA-001.2 — a checagem acontece DEPOIS da resolucao DNS."""
        with pytest.raises(BlockedHost) as exc:
            validate_url("https://interno.exemplo.com", resolved_ips=("10.1.2.3",))
        assert "10.1.2.3" in str(exc.value)

    def test_um_ip_privado_entre_varios_ja_rejeita(self) -> None:
        with pytest.raises(BlockedHost):
            validate_url("https://exemplo.com", resolved_ips=("93.184.216.34", "127.0.0.1"))

    def test_sem_ip_resolvido_e_rejeitado(self) -> None:
        with pytest.raises(BlockedHost):
            validate_url("https://exemplo.com", resolved_ips=())

    def test_localhost_literal_e_rejeitado(self) -> None:
        with pytest.raises(BlockedHost):
            validate_url("http://localhost:8000", resolved_ips=("127.0.0.1",))


class TestAllowPrivateHosts:
    def test_flag_libera_ip_privado(self) -> None:
        """CA-001.2 — ALLOW_PRIVATE_HOSTS=true permite analisar intranet."""
        validada = validate_url(
            "http://localhost:8000/a",
            resolved_ips=("127.0.0.1",),
            allow_private_hosts=True,
        )
        assert validada.host == "localhost"

    def test_flag_nao_libera_esquema_proibido(self) -> None:
        with pytest.raises(UnsupportedScheme):
            validate_url("file:///etc/passwd", resolved_ips=(), allow_private_hosts=True)


class TestNormalizacao:
    def test_host_minusculo_e_fragmento_removido(self) -> None:
        assert normalize_url("HTTPS://Exemplo.COM/Artigo#secao") == "https://exemplo.com/Artigo"

    def test_barra_final_da_raiz_e_preservada_sem_duplicar(self) -> None:
        assert normalize_url("https://exemplo.com") == "https://exemplo.com/"

    def test_query_e_preservada(self) -> None:
        assert normalize_url("https://exemplo.com/a?b=1&c=2") == "https://exemplo.com/a?b=1&c=2"

    def test_porta_default_e_removida(self) -> None:
        assert normalize_url("https://exemplo.com:443/a") == "https://exemplo.com/a"
        assert normalize_url("http://exemplo.com:80/a") == "http://exemplo.com/a"
