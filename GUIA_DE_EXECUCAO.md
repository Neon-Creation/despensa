# Rodar a API, o painel e a ESP32-CAM

| Componente | Repositório | Endereço local |
|---|---|---|
| API e SQLite | [despensa](https://github.com/Neon-Creation/despensa) | `http://localhost:8000` |
| Dashboard web | [dashboard-despesa](https://github.com/Neon-Creation/dashboard-despesa) | `http://127.0.0.1:8080` com o comando abaixo |
| Captura em rajada por USB | `visualizador.py` em `despensa` | `http://127.0.0.1:8090` por padrão |
| Prévia USB opcional | `visualizador_camera.py` em `despensa` | `http://127.0.0.1:5001` |

Use versões dos dois repositórios que implementem `/leituras` e o fluxo de cadastro automático. Para o passo a passo sem hardware, rode apenas a API e o painel, e envie uma foto pelo simulador.

## 1. Inicie a API

No diretório `despensa`, copie `.env.example` para `.env` e gere duas chaves distintas com `openssl rand -hex 32`. Configure `API_KEY_ESP32` e `API_KEY_DASHBOARD`. O campo legado `API_KEY` pode ficar vazio.

```bash
cp .env.example .env
# Edite .env com as chaves antes de iniciar o container.
docker compose up -d --build
curl http://localhost:8000/health
```

O retorno saudável é `{"status":"ok","database":"connected"}`. As rotas podem ser exploradas em <http://localhost:8000/docs>. Para buscar com o Groq, configure `GROQ_API_KEY` antes de iniciar o container.

## 2. Inicie o dashboard

No diretório `dashboard-despesa`, configure `DESPENSA_API_URL=http://127.0.0.1:8000` e `DESPENSA_API_KEY` com o valor de `API_KEY_DASHBOARD`, no ambiente do processo que serve o painel. Em um ambiente remoto, use o endereço da API acessível a partir do servidor do dashboard. Mantenha a chave no servidor.

```bash
bun install --frozen-lockfile
bun run dev --host 127.0.0.1 --port 8080
```

Abra <http://127.0.0.1:8080>. A página Status mostra a conectividade. Estoque e histórico acompanham os eventos. Em caso de desconexão, o painel volta a consultar a API periodicamente.

## 3. Envie uma captura

**Com a placa.** Configure a URL de `/upload` e a chave ESP32 em `firmware/secrets.h`. Para testar uma API do computador na mesma rede, use o IP local do computador na URL. Grave o firmware, conecte a placa ao Wi-Fi pelo portal quando necessário e pressione o botão físico enquadrando um único código de barras. O visualizador USB é opcional. Veja os comandos na [configuração da câmera](README.md#câmera-e-ferramentas-locais).

**Em rajada por USB.** Com a placa conectada e apenas um programa usando a
porta serial, execute `python3 visualizador.py --porta /dev/ttyACM0` no
diretório `despensa`. Abra <http://127.0.0.1:8090> e use o botão físico ou
o botão da página. O computador envia a foto selecionada à API. Feche o
visualizador de rajada para voltar ao botão por Wi-Fi. Veja a
[configuração do modo USB](README.md#captura-em-rajada-pelo-usb).

**Com uma foto de exemplo.** No diretório `despensa`, com Python e as dependências instalados, aponte o simulador para a API ativa para acompanhar a leitura no painel.

```bash
python3 simular_esp32.py imagens/miojo.jpg \
  --url http://localhost:8000/upload --chave SUA_CHAVE_ESP32
```

O histórico deve mostrar a leitura. Se o produto for identificado, ele aparece no estoque com a quantidade atualizada. Se for novo e as fontes não o identificarem, complete o cadastro no formulário do painel. Em caso de ambiguidade, reenquadre para deixar apenas um código na foto.

## Dúvidas frequentes

| Sintoma | Verificação |
|---|---|
| Painel sem configuração | Confira `DESPENSA_API_URL` e `DESPENSA_API_KEY` no processo que serve o painel |
| Upload rejeitado com 401 ou 403 | Confira a chave própria da ESP32 e a URL completa de `/upload` |
| Placa sem acesso à API local | Teste o endereço de rede do computador na mesma rede Wi-Fi e confira a porta 8000 no seu firewall |
| Porta USB ocupada | Feche o monitor serial e outros programas que usam a porta da ESP32 |
| Prévia sem imagens por alguns segundos | Aguarde o upload da captura física terminar. A placa atende a serial após o envio |

Para a lista de rotas, formatos dos eventos e testes, consulte o [README](README.md).
