# Rodar a API, o painel e a ESP32-CAM

| Componente | Repositório | Endereço local |
|---|---|---|
| API e SQLite | [despensa](https://github.com/Neon-Creation/despensa) | `http://localhost:8000` |
| Dashboard web | [dashboard-despesa](https://github.com/Neon-Creation/dashboard-despesa) | `http://127.0.0.1:8080` com o comando abaixo |
| Captura em rajada por USB | `visualizador.py` em `despensa` | `http://127.0.0.1:8090` por padrão |
| Prévia USB opcional | `visualizador_camera.py` em `despensa` | `http://127.0.0.1:5001` |

Use versões dos dois repositórios que implementem `/leituras` e o fluxo de cadastro automático. Para o passo a passo sem hardware, rode apenas a API e o painel, e envie uma foto pelo simulador.

Para obter um endereço HTTPS público, siga a seção [Publicar a API no Render com Neon](#publicar-a-api-no-render-com-neon).

## 1. Inicie a API

No diretório `despensa`, copie `.env.example` para `.env` e gere chaves distintas com `openssl rand -hex 32`. Configure `API_KEY_ESP32`, `API_KEY_DASHBOARD` e `API_KEY_VISUALIZADOR`. Deixe `API_KEY` vazio e preencha `ESP32_DEVICE_ID` com o ID mostrado pela placa na serial.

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

**Com a placa.** Configure a URL de `/upload` e a chave ESP32 em `firmware/secrets.h`. Para testar uma API do computador na mesma rede, use o IP local do computador na URL. Grave o firmware. Envie `ID` no monitor serial a 921600 baud e salve os caracteres após `ESP32_ID|` como `ESP32_DEVICE_ID` na API. Conecte a placa ao Wi-Fi pelo portal quando necessário e pressione o botão físico enquadrando um único código de barras. O visualizador USB é opcional. Veja os comandos na [configuração da câmera](README.md#câmera-e-ferramentas-locais).

**Em rajada por USB.** Com a placa conectada e apenas um programa usando a
porta serial, execute `python3 visualizador.py --porta /dev/ttyACM0` no
diretório `despensa`. Abra <http://127.0.0.1:8090> e use o botão físico ou
o botão da página. O computador usa `API_KEY_VISUALIZADOR` para enviar a foto à URL de upload configurada em `API_URL`. Feche o
visualizador de rajada para voltar ao botão por Wi-Fi. Veja a
[configuração do modo USB](README.md#captura-em-rajada-pelo-usb).

**Com uma foto de exemplo.** No diretório `despensa`, com Python e as dependências instalados, aponte o simulador para a API ativa para acompanhar a leitura no painel.

```bash
python3 simular_esp32.py imagens/miojo.jpg \
  --url http://localhost:8000/upload
```

O histórico deve mostrar a leitura. Se o produto for identificado, ele aparece no estoque com a quantidade atualizada. Se for novo e as fontes não o identificarem, complete o cadastro no formulário do painel. Em caso de ambiguidade, reenquadre para deixar apenas um código na foto.

## Dúvidas frequentes

| Sintoma | Verificação |
|---|---|
| Painel sem configuração | Confira `DESPENSA_API_URL` e `DESPENSA_API_KEY` no processo que serve o painel |
| Upload rejeitado com 401 ou 403 | Confira o ID cadastrado e a chave da placa no modo Wi-Fi, ou a chave do visualizador no modo USB. Use a URL completa de `/upload` |
| Placa sem acesso à API local | Teste o endereço de rede do computador na mesma rede Wi-Fi e confira a porta 8000 no seu firewall |
| Porta USB ocupada | Feche o monitor serial e outros programas que usam a porta da ESP32 |
| Prévia sem imagens por alguns segundos | Aguarde o upload da captura física terminar. A placa atende a serial após o envio |

Para a lista de rotas, formatos dos eventos e testes, consulte o [README](README.md).

## Publicar a API no Render com Neon

O plano gratuito do Render fornece a URL HTTPS da API. O PostgreSQL do Neon guarda o estoque e as leituras entre reinícios. Para uso leve, os dois planos custam US$ 0 dentro das cotas. O Render suspende a API após 15 minutos sem tráfego e pode levar cerca de um minuto para reativá-la. [Limites do Render](https://render.com/docs/free) · [Plano gratuito do Neon](https://neon.com/pricing)

1. No Neon, crie um projeto **Free** na região **AWS US East (N. Virginia)**. Em **Connect**, copie a URL PostgreSQL com as opções TLS fornecidas pelo Neon. [Console do Neon](https://console.neon.tech/)
2. Envie a versão com o `render.yaml` ao repositório `Neon-Creation/despensa`. No Render, escolha **New → Blueprint**, vincule o repositório, selecione o branch com o arquivo e informe a URL do Neon em `DATABASE_URL` e o ID da placa em `ESP32_DEVICE_ID`. O Blueprint seleciona o plano **Free** e gera chaves distintas para a placa, o dashboard e o visualizador. Em um serviço existente, confira o ID em **Environment** antes do deploy. Se já usa o Groq, cadastre `GROQ_API_KEY` no ambiente do serviço. [Dashboard do Render](https://dashboard.render.com/)
3. Abra `/health` na URL pública atribuída pelo Render. Aguarde o JSON com `"status":"ok"` e `"database":"connected"` antes de configurar os clientes.
4. Se já tem estoque e leituras no SQLite, importe o banco conforme a seção abaixo antes de voltar a cadastrar produtos ou enviar fotos.
5. No servidor do dashboard, defina `DESPENSA_API_URL` como a URL base e `DESPENSA_API_KEY` como o valor de `API_KEY_DASHBOARD` no Render. Para o firmware, use a URL HTTPS com `/upload`, o valor de `API_KEY_ESP32` e a CA raiz que valida o certificado do host em `firmware/secrets.h`. Para o visualizador, use a mesma URL de upload e a chave `API_KEY_VISUALIZADOR` no ambiente local. Se a API estiver suspensa, abra `/health` e aguarde a resposta antes da primeira foto. A placa tem timeout de 15 segundos por tentativa.

### Importar o estoque local

Faça uma cópia do SQLite que contém seu estoque. Se a API local estiver no Docker Compose, rode estes comandos dentro de `despensa` para obter um snapshot consistente do volume.

```sh
docker compose exec api python -c "import os, sqlite3; sqlite3.connect(os.environ['DATABASE_PATH']).backup(sqlite3.connect('/tmp/estoque-local.db'))"
docker compose cp api:/tmp/estoque-local.db ./estoque-local.db
```

Com o ambiente virtual local ativo, instale as dependências da API com `python -m pip install -r api/requirements.txt`. Defina `DATABASE_URL` no ambiente do terminal com a URL do Neon e rode `python -m api.migrar_sqlite estoque-local.db`. Use o caminho real do seu snapshot. O importador copia produtos, quantidades e histórico em uma transação e exige um destino vazio. Mantenha a URL e as chaves fora do Git.
