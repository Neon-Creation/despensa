# Rodar o projeto: API pública, dashboard e ESP32-S3-CAM

O projeto reúne [despensa](https://github.com/Neon-Creation/despensa) (API, firmware e ferramentas USB) e [dashboard-despesa](https://github.com/Neon-Creation/dashboard-despesa) (painel). A API **já está no Render** em [https://despensa-api-7nln.onrender.com](https://despensa-api-7nln.onrender.com), com PostgreSQL no Neon. Para usar o projeto, não é necessário iniciar a API no computador. O Render executa o `api/Dockerfile` deste repositório e usa as variáveis do **Environment**; `render.yaml` descreve a infraestrutura para uma nova implantação.

| Componente | Endereço ou local |
|---|---|
| API pública | `https://despensa-api-7nln.onrender.com` |
| Banco de estoque e leituras | Neon PostgreSQL, acessível somente pela API |
| Dashboard local | `http://127.0.0.1:8080` |
| Prévia USB opcional | `http://127.0.0.1:5001` |
| Visualizador de rajada USB opcional | `http://127.0.0.1:8090` |

## 1. Instale as ferramentas e dependências

Instale [Git](https://git-scm.com/downloads), [Python 3.10+](https://www.python.org/downloads/) e [Bun](https://bun.sh/docs/installation). Para gravar a placa, instale também a [Arduino IDE](https://www.arduino.cc/en/software) e o pacote [Arduino ESP32 da Espressif](https://docs.espressif.com/projects/arduino-esp32/en/latest/installing.html). Docker é opcional e só é necessário para executar a API local.

No **Windows**, use PowerShell, adicione Python ao PATH durante a instalação e abra um terminal novo após instalar Bun. No **Linux/macOS**, use o gerenciador do sistema ou as páginas oficiais. Confira `bun --version` e `py -3 --version` (Windows) ou `python3 --version` (Linux/macOS).

Clone os dois repositórios na mesma pasta:

```sh
git clone https://github.com/Neon-Creation/despensa.git
git clone https://github.com/Neon-Creation/dashboard-despesa.git
```

Para as ferramentas Python de leitura, instale zbar: no **Debian/Ubuntu**, `sudo apt install libzbar0`; no **macOS**, `brew install zbar`. No **Windows**, as DLLs acompanham a distribuição Windows do pyzbar; veja [as instruções do projeto](https://github.com/NaturalHistoryMuseum/pyzbar#installation) se a importação falhar. Apenas para usar o dashboard, Python e zbar não são necessários.

Entre em `despensa` e crie um ambiente Python. `requirements.txt` instala API, serial, visualizadores e scripts; `api/requirements.txt` instala somente a API. Não é necessário ativar o ambiente.

**Windows (PowerShell):**

```powershell
cd despensa
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

**Linux/macOS:**

```sh
cd despensa
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Nos comandos seguintes, use `.\.venv\Scripts\python.exe` no Windows ou `.venv/bin/python` no Linux/macOS para executar os scripts. Volte à pasta pai antes de entrar no dashboard.

## 2. Configure e inicie o dashboard

No [Render Dashboard](https://dashboard.render.com/), abra o serviço `despensa-api` no workspace **My Workspace** e consulte **Environment**. Copie **o valor** de `API_KEY_DASHBOARD` para `dashboard-despesa/.env.local`, um arquivo ignorado pelo Git:

```dotenv
DESPENSA_API_URL=https://despensa-api-7nln.onrender.com
DESPENSA_API_KEY=COLE_AQUI_O_VALOR_DE_API_KEY_DASHBOARD
```

Não use as chaves da ESP32 ou do visualizador no dashboard. A chave pertence apenas ao servidor do painel, nunca a uma variável `VITE_*`. No diretório `dashboard-despesa`, instale as dependências e inicie:

```sh
bun install --frozen-lockfile
bun --env-file=.env.local run dev --host 127.0.0.1 --port 8080
```

Abra [http://127.0.0.1:8080](http://127.0.0.1:8080). A tela **Status** mostra a conexão. Estoque e leituras acompanham os eventos; se a conexão cair, o painel consulta os dados periodicamente. Reinicie o comando após alterar `.env.local`. O `--env-file` garante que o servidor TanStack Start receba as variáveis também no Windows.

## 3. Configure a ESP32-S3-CAM

O firmware usa a câmera **Freenove ESP32-S3-CAM** com botão entre **GPIO 42** e **GND**. Copie `despensa/firmware/secrets.h.example` para `despensa/firmware/secrets.h` (ignorado pelo Git). Configure `API_URL` como `https://despensa-api-7nln.onrender.com/upload`, `API_KEY` com o valor de `API_KEY_ESP32` do Render e `CA_CERT_ROOT` com a CA raiz que valida o certificado HTTPS atual. O exemplo contém a CA usada pela API no momento; se a cadeia TLS mudar, atualize o certificado antes de gravar a placa.

Na Arduino IDE, selecione **ESP32S3 Dev Module**, instale as bibliotecas **ArduinoJson 7** e **WiFiManager 2**, abra `firmware/esp32_cam.ino` e escolha a porta USB da placa (por exemplo, `COM5` no Windows, `/dev/ttyACM0` no Linux ou `/dev/cu.usbmodem*` no macOS). Configure PSRAM conforme o módulo e grave. A placa testada tem flash de 16 MB e PSRAM de 8 MB. Feche o monitor serial e os visualizadores antes de gravar.

Abra o monitor serial em **921600 baud**, envie `ID` com quebra de linha e copie os 12 caracteres após `ESP32_ID|`. Configure esse valor como `ESP32_DEVICE_ID` no **Environment** do serviço Render e aguarde o deploy da configuração. O upload Wi-Fi da API pública exige esse ID no cabeçalho `X-ESP32-ID` e a chave dedicada em `X-API-Key`.

Se necessário, conecte-se à rede `ESP32-CAM-Setup` e abra [http://192.168.4.1](http://192.168.4.1) para configurar o Wi-Fi. Enquadre um único código de barras inteiro e nítido e pressione o botão físico uma vez. Verifique **Leituras** e **Produtos** no dashboard. `sem_codigo` no histórico indica que nenhuma leitura foi decodificada naquela foto.

## 4. Use a prévia ou a rajada USB (opcional)

Execute os comandos no diretório `despensa`, com as dependências Python instaladas. Só um programa pode usar a porta serial por vez. Substitua `COM5` ou `/dev/ttyACM0` pela porta da sua placa.

**Prévia sem upload, Windows:**

```powershell
.\.venv\Scripts\python.exe visualizador_camera.py --porta COM5
```

**Prévia sem upload, Linux/macOS:**

```sh
.venv/bin/python visualizador_camera.py --porta /dev/ttyACM0
```

Abra [http://127.0.0.1:5001](http://127.0.0.1:5001). Para listar portas, use o Python do ambiente virtual com `-m serial.tools.list_ports`. A prévia não altera o estoque.

Para uma **rajada que envia foto à API**, configure em `despensa/.env` `API_URL=https://despensa-api-7nln.onrender.com/upload` e `API_KEY_VISUALIZADOR` com seu valor no Render. Feche a prévia e execute `.\.venv\Scripts\python.exe visualizador.py --porta COM5` no Windows ou `.venv/bin/python visualizador.py --porta /dev/ttyACM0` no Linux/macOS. Abra [http://127.0.0.1:8090](http://127.0.0.1:8090). Quando a API identifica o código, a rajada modifica o estoque. Fechar o visualizador devolve o botão ao modo Wi-Fi.

## API local para desenvolvimento (opcional)

Instale [Docker Desktop](https://www.docker.com/products/docker-desktop/) no Windows/macOS ou [Docker Engine e Compose](https://docs.docker.com/engine/install/) no Linux. Copie `despensa/.env.example` para `despensa/.env` (`Copy-Item .env.example .env` no PowerShell; `cp .env.example .env` no Linux/macOS). Defina chaves **diferentes** para `API_KEY_ESP32`, `API_KEY_DASHBOARD` e `API_KEY_VISUALIZADOR`. Deixe `API_KEY` e `DATABASE_URL` vazios para usar SQLite. Configure `ESP32_DEVICE_ID` se for usar a placa.

No diretório `despensa`:

```sh
docker compose up -d --build
```

Confira [http://127.0.0.1:8000/health](http://127.0.0.1:8000/health) e [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs). A resposta saudável inclui `"status":"ok"` e `"database":"connected"`. O volume Docker preserva o SQLite entre reinícios. Para ligar o dashboard à API local, mude `DESPENSA_API_URL` para `http://127.0.0.1:8000` e reinicie o painel. A ESP32 precisa do **IP do computador na rede**, não de `localhost`. Desligue com `docker compose down`.

Para publicar outra instância, use `render.yaml` como Blueprint e forneça `DATABASE_URL` do Neon com TLS e `ESP32_DEVICE_ID`. O Blueprint gera as três chaves dedicadas. O serviço público acima já está implantado. Consulte o [README](README.md) para contrato HTTP, migração SQLite e scripts adicionais.

## Problemas comuns

| Sintoma | Verifique |
|---|---|
| “Serviço não configurado” | `.env.local`, nomes das duas variáveis e reinício com `bun --env-file=.env.local run dev` |
| `401` ou `403` no upload Wi-Fi | URL `/upload`, `API_KEY_ESP32`, ID cadastrado e deploy concluído |
| `401` ou `403` na rajada USB | `API_KEY_VISUALIZADOR` e `API_URL` em `despensa/.env` |
| Falha TLS na ESP32 | CA raiz correspondente à cadeia HTTPS atual em `firmware/secrets.h` |
| Porta serial ocupada | Feche monitor serial, prévia e rajada antes de abrir outro programa |
| `sem_codigo` | Código inteiro, foco, luz e distância da câmera |

O [healthcheck público](https://despensa-api-7nln.onrender.com/health) pode demorar após inatividade no plano gratuito do Render. Aguarde a resposta antes da primeira captura.
