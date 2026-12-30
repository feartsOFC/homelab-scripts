"""ferramentas/checar-segredos.sh: roda o script de verdade numa pasta temporária com arquivos de exemplo.

HOME aponta para uma pasta temporária (o ~/.checar-segredos-pessoais de quem roda não entra no teste). Os valores
de exemplo são falsos e montados por partes, para este arquivo não ser pego pelo próprio checador.
"""
import os
import subprocess
import tempfile
import unittest

from tests.apoio import RAIZ

SCRIPT = os.path.join(RAIZ, "ferramentas", "checar-segredos.sh")
WEBHOOK = "https://discord.com/api/" + "webhooks/123456789/abcDEF_ghi-jkl"
GHP = "ghp" + "_" + "A1b2C3d4E5f6G7h8I9j0K1l2"


class TestChecarSegredos(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "home")
        self.pasta = os.path.join(self.tmp.name, "repo")
        os.makedirs(self.home)
        os.makedirs(self.pasta)

    def escrever(self, nome, texto):
        caminho = os.path.join(self.pasta, nome)
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        with open(caminho, "w") as f:
            f.write(texto)

    def checar(self, *extra):
        env = {**os.environ, "HOME": self.home, "GIT_CONFIG_GLOBAL": "/dev/null"}
        r = subprocess.run(["bash", SCRIPT, self.pasta, *extra], capture_output=True, text=True, env=env, timeout=60)
        return r.returncode, r.stdout

    def assertPega(self, texto, *extra):
        self.escrever("arquivo.txt", texto)
        rc, out = self.checar(*extra)
        self.assertEqual(rc, 1, f"deveria pegar: {texto!r}\n{out}")
        return out

    def assertLimpo(self, texto, *extra):
        self.escrever("arquivo.txt", texto)
        rc, out = self.checar(*extra)
        self.assertEqual(rc, 0, f"não deveria pegar: {texto!r}\n{out}")
        self.assertIn("OK: nada suspeito", out)

    # --- o que tem que pegar ---
    def test_pega_segredos(self):
        for texto in (f"URL = '{WEBHOOK}'\n",
                      f"git remote add origin https://{GHP}@github.com/x/y\n",
                      "-----BEGIN OPENSSH " + "PRIVATE KEY-----\n",
                      'senha' + ' = "correto-cavalo-bateria"\n',
                      "api_key" + ": Zm9vYmFyYmF6cXV4\n",
                      "login admin/" + "admin no primeiro acesso\n",
                      "Authorization: PVEAPI" + "Token=root@pam!x=1234\n"):
            with self.subTest(texto=texto):
                self.assertPega(texto)

    def test_pega_formatos_da_documentacao(self):
        # 26/12/2026: maiúscula, negrito, crases, símbolo no valor e sem dois-pontos passavam sem alerta
        for texto in ("Senha" + ": `ab1c`\n",
                      "**Senha" + ":** Cavalo!Bateria9\n",
                      "login ana, senha" + " `x9k2` no painel\n",
                      "a senha" + " é `x9k2`\n",
                      "TOKEN" + "=abcdef1234567890\n",
                      "senha" + ": P@ssw0rd!2026\n"):
            with self.subTest(texto=texto):
                self.assertPega(texto)

    def test_valor_com_simbolo_ou_crase_sai_mascarado(self):
        for valor in ("P@ssw0rd!2026", "`P@ssw0rd!2026`"):
            with self.subTest(valor=valor):
                self.assertNotIn("ssw0rd", self.assertPega("Senha" + f": {valor}\n"))

    def test_valor_curto_longe_da_palavra_senha_sai_mascarado(self):
        self.assertNotIn("x9k2", self.assertPega("senha" + " nova do painel: `x9k2`\n"))

    def test_senha_padrao_que_ja_nao_vale_e_anotacao(self):
        padrao = "admin/" + "admin"
        self.assertLimpo(f"login novo ok e `{padrao}` recusado\n")
        self.assertLimpo(f"`{padrao}` não vale mais\n")
        # só o trecho é descontado: outro segredo na mesma linha continua barrado
        self.assertPega(f"`{padrao}` não vale mais, senha" + " nova: `x9k2`\n")

    def test_exemplos_e_caminhos_passam(self):
        for texto in ('{"X-Token": "token-de-teste"}\n',
                      "X-Wake-Token: SEU_TOKEN\n",
                      "Senha: `/root/credenciais-x.txt`\n",
                      "senhas e `.env` reais nunca entram aqui\\n",
                      "WEBHOOK=https://discord.com/api/webhooks/... (chmod 600)\\n",
                      "abre **sem senha**: `OpcaoDoPrograma=true`\n",
                      'publicKeyToken="31bf3856ad364e35"\n'):
            with self.subTest(texto=texto):
                self.assertLimpo(texto)
        self.assertPega('{"token' + '": "token-de-teste-x9K2p"}\n')  # parecido com exemplo não basta

    def test_valor_sai_mascarado(self):
        out = self.assertPega('password' + ' = "SuperSecreta123"\n')
        self.assertIn("<…>", out)
        self.assertNotIn("SuperSecreta123", out)
        self.assertIn("arquivo.txt:1:", out)

    # --- o que não pode pegar ---
    def test_ler_de_arquivo_ou_ambiente_nao_e_vazamento(self):
        for texto in ('token = os.environ["DISCORD_TOKEN"]\n',
                      'token = os.getenv("TOKEN_X")\n',
                      'senha = json.load(open("/root/x.json"))["senha"]\n',
                      'PASSWORD=${PASSWORD_DO_ENV}\n',
                      'read -rsp "senha: " password\n',
                      "texto qualquer sem nada\n",
                      "token curto = abc\n"):
            with self.subTest(texto=texto):
                self.assertLimpo(texto)

    def test_falso_positivo_conhecido_lerToken(self):
        # Era falso positivo até 08/12/2026: token recebe lerToken() (só chama uma função) e "lerToken" tem 8 letras.
        self.assertLimpo("const token = " + "lerToken();\n")

    def test_valor_literal_continua_barrado(self):
        # a exceção de 08/12/2026 vale só quando o VALOR é uma chamada de função; literal continua barrado,
        # inclusive com uma chamada depois na mesma linha
        self.assertPega("token = " + "'abcdef1234567890'\n")
        self.assertPega("token = " + "'abcdef1234567890'; usar(token)\n")
        self.assertPega("api_key: " + "Zm9vYmFyYmF6cXV4  # ler()\n")

    def test_falso_positivo_conhecido_ml_token(self):
        # Mesmo caso no xeon-watch (hoje só no histórico): token recebe ml_token(). Corrigido em 08/12/2026.
        self.assertLimpo("    token = " + "ml_token()\n")

    # --- modo --publico ---
    def test_dados_pessoais_so_no_modo_publico(self):
        # montados por partes para este arquivo não ser barrado no próprio repositório público
        for texto in ("mac do PC: " + ":".join(["aa", "bb", "cc", "dd", "ee", "ff"]) + "\n",
                      "contato: alguem@" + "g" + "mail.com\n",
                      "tailscale 100." + "101.102.103\n",
                      "servidor.tail1234." + "ts" + ".net\n",
                      "entra pela tail" + "net\n"):
            with self.subTest(texto=texto):
                self.assertLimpo(texto)
                self.assertPega(texto, "--publico")

    def test_ip_fora_da_faixa_do_tailscale_passa(self):
        # faixa do Tailscale = 100.64/10 (de 100.64 a 100.127): 100.128 e 100.63 ficam fora
        self.assertLimpo("ips 100.128.1.1 e 100.63.1.1 e 192.168.1.20\n", "--publico")

    def test_padroes_pessoais_do_home(self):
        with open(os.path.join(self.home, ".checar-segredos-pessoais"), "w") as f:
            f.write("# nomes da casa\nFulano\n\nBeltrano\n")
        self.assertPega("o PC do Beltrano\n", "--publico")
        self.assertLimpo("o PC do Beltrano\n")  # sem --publico os nomes não contam
        self.assertLimpo("o PC do Ciclano\n", "--publico")

    def test_o_proprio_script_e_o_git_ficam_de_fora(self):
        self.escrever("checar-segredos.sh", f"exemplo: {WEBHOOK}\n")
        self.escrever(".git/config", f"url = {WEBHOOK}\n")
        rc, out = self.checar()
        self.assertEqual(rc, 0, out)

    def test_historico_git(self):
        # segredo commitado e apagado depois: some da pasta mas continua no histórico
        g = ["git", "-C", self.pasta, "-c", "user.name=teste", "-c", "user.email=teste@exemplo.invalid",
             "-c", "commit.gpgsign=false"]
        env = {**os.environ, "HOME": self.home, "GIT_CONFIG_GLOBAL": "/dev/null"}
        subprocess.run(["git", "init", "-q", self.pasta], check=True, env=env)
        self.escrever("config.py", f"URL = '{WEBHOOK}'\n")
        subprocess.run(g + ["add", "."], check=True, env=env)
        subprocess.run(g + ["commit", "-qm", "1"], check=True, env=env)
        self.escrever("config.py", 'URL = os.environ["URL"]\n')
        subprocess.run(g + ["commit", "-qam", "2"], check=True, env=env)
        rc, out = self.checar()
        self.assertEqual(rc, 1, out)
        # 2 linhas: o "+URL = ..." do 1º commit e o "-URL = ..." do 2º (a remoção também mostra o valor)
        self.assertIn("HISTÓRICO GIT: 2 linha(s) suspeitas", out)
        self.assertNotIn("config.py:1:", out)  # a pasta em si está limpa
        self.assertRegex(out, r"[0-9a-f]{7,} config\.py \| \+URL")  # diz o commit e o arquivo
        self.assertNotIn("abcDEF_ghi", out)

    def test_historico_ignora_o_checador_e_o_sincronizar(self):
        # 15/12/2026: a exclusão apontava scripts/checar-segredos.sh, mas aqui ele fica em ferramentas/; com os padrões
        # do próprio checador e do sincronizar.sh no histórico, o sincronizar.sh saía sempre com "PAROU".
        g = ["git", "-C", self.pasta, "-c", "user.name=teste", "-c", "user.email=teste@exemplo.invalid",
             "-c", "commit.gpgsign=false"]
        env = {**os.environ, "HOME": self.home, "GIT_CONFIG_GLOBAL": "/dev/null"}
        subprocess.run(["git", "init", "-q", self.pasta], check=True, env=env)
        for nome in ("ferramentas/checar-segredos.sh", "sincronizar.sh"):
            self.escrever(nome, f"exemplo: {WEBHOOK}\n")
        subprocess.run(g + ["add", "."], check=True, env=env)
        subprocess.run(g + ["commit", "-qm", "1"], check=True, env=env)
        self.escrever("sincronizar.sh", "limpo\n")  # a versão atual do sincronizar.sh continua checada na pasta
        subprocess.run(g + ["commit", "-qam", "2"], check=True, env=env)
        rc, out = self.checar()
        self.assertEqual(rc, 0, out)
        # outro arquivo com segredo no histórico continua sendo pego
        self.escrever("outro.py", f"URL = '{WEBHOOK}'\n")
        subprocess.run(g + ["add", "."], check=True, env=env)
        subprocess.run(g + ["commit", "-qm", "3"], check=True, env=env)
        self.escrever("outro.py", "limpo\n")
        subprocess.run(g + ["commit", "-qam", "4"], check=True, env=env)
        rc, out = self.checar()
        self.assertEqual(rc, 1, out)
        self.assertIn("HISTÓRICO GIT: 2 linha(s) suspeitas", out)

    def test_sem_pasta_mostra_uso(self):
        r = subprocess.run(["bash", SCRIPT], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("uso:", r.stderr)


if __name__ == "__main__":
    unittest.main()
