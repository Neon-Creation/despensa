# Despensa

A ESP32-CAM registra produtos por código de barras. A [API pública](https://despensa-api-7nln.onrender.com/health) roda no Render com PostgreSQL no Neon; uma API local opcional usa SQLite. O [dashboard](https://github.com/Neon-Creation/dashboard-despesa) acompanha as leituras em tempo real. Consulte o [guia de execução](GUIA_DE_EXECUCAO.md) para instalar as dependências e rodar o painel e a câmera no Windows, Linux ou macOS.

## Fluxo de leitura

1. No modo Wi-Fi, pressione o botão físico uma vez com um produto no enquadramento. A placa tira uma foto JPEG e envia `file` e `sessao` por Wi-Fi em `POST /upload`. Em falha de transporte ou resposta 5xx, ela pode reenviar a mesma imagem uma vez com a mesma sessão.
2. A API lê o código de barras em memória. Se o produto estiver cadastrado, soma uma unidade. Quando detecta mais de um GTIN válido, registra uma leitura ambígua e aguarda uma nova captura com apenas um produto.
3. Para um GTIN válido e novo, a API tenta os catálogos e depois o Groq, quando configurado. Se houver uma identificação, cadastra o produto com quantidade 1 e registra a origem na mesma transação.
4. Se a busca terminar sem identificação, a API registra o resultado e envia `produto-nao-cadastrado`. O painel abre o formulário para preencher e confirmar o cadastro manualmente.

A [captura em rajada por USB](#captura-em-rajada-pelo-usb) é outro modo de usar o mesmo botão. Nos dois modos, a mesma API recebe a foto, identifica o GTIN e atualiza o painel.

## API pública e API local opcional

O serviço atual usa `https://despensa-api-7nln.onrender.com` como URL base. No Render, `API_KEY_ESP32`, `API_KEY_DASHBOARD`, `API_KEY_VISUALIZADOR`, `ESP32_DEVICE_ID` e `DATABASE_URL` ficam em **Environment**. O dashboard usa a chave do seu papel no servidor; firmware e visualizador usam suas próprias chaves. A rota [`/health`](https://despensa-api-7nln.onrender.com/health) verifica também o banco. Veja o [passo a passo](GUIA_DE_EXECUCAO.md) para usar esse serviço sem iniciar uma API local.

Para uma instância isolada no computador:

Copie `.env.example` para `.env`. Gere uma chave diferente para cada cliente com `openssl rand -hex 32` e preencha `API_KEY_ESP32`, `API_KEY_DASHBOARD` e `API_KEY_VISUALIZADOR`. Deixe a chave legada `API_KEY` vazia. Para habilitar o PUT, configure `ESP32_DEVICE_ID` com o identificador da placa no [monitor serial](#firmware-esp32-s3-cam).

```bash
cp .env.example .env
# Edite .env com as chaves antes de iniciar.
docker compose up --build
```

A API e a documentação interativa ficam em <http://localhost:8000/health> e <http://localhost:8000/docs>. O healthcheck deve retornar `{"status":"ok","database":"connected"}`. O Docker usa o volume `despensa_data` para manter o estoque e o histórico entre reinícios. Um volume novo começa vazio.

Você também pode iniciar o servidor diretamente após instalar as dependências da seção [Scripts locais](#scripts-locais). Aponte a API para um banco próprio e use as chaves definidas no `.env` ou no ambiente.

```bash
DATABASE_PATH=./despensa-local.db python3 -m api.main
```

Para testar um upload por software, use o valor configurado em `API_KEY_VISUALIZADOR`. Use outra sessão para simular uma nova captura.

```bash
curl http://localhost:8000/upload \
  -H "X-API-Key: SUA_CHAVE_VISUALIZADOR" \
  -F "sessao=teste-miojo-01" \
  -F "file=@imagens/miojo.jpg"
```

Se o código da foto continuar sem cadastro após a busca, cadastre-o pelo painel ou por `POST` com a chave do dashboard e o código devolvido no upload. A imagem acima corresponde a `7891079013373`.

```bash
curl -X POST http://localhost:8000/produto/7891079013373 \
  -H "X-API-Key: SUA_CHAVE_DASHBOARD" \
  -H "Content-Type: application/json" \
  -d '{"nome":"Macarrão instantâneo","conteudo":"85 g","origem":"manual"}'
```

O cadastro inicia com uma unidade por padrão. Para um produto existente, o cadastro preserva a contagem atual quando `quantidade` está ausente. Também aceita `marca`, `conteudo`, `foto_url` (HTTP ou HTTPS) e `origem`.

## Contrato HTTP

Envie a chave no cabeçalho `X-API-Key` nas rotas autenticadas.

| Método | Rota | Chave | Função |
|---|---|---|---|
| `GET` | `/health` | Pública | Verifica a API e o acesso ao banco |
| `POST` | `/upload` | ESP32 cadastrada ou visualizador | Recebe uma imagem e registra a tentativa |
| `GET` | `/estoque` | ESP32 ou dashboard | Lista os produtos. `total` conta os códigos cadastrados |
| `GET` | `/produto/{codigo}` | ESP32 ou dashboard | Consulta um produto, com foto e origem quando disponíveis |
| `PUT` | `/produto/{codigo}` | ESP32 cadastrada | Cadastra ou atualiza um produto |
| `POST` | `/produto/{codigo}` | Dashboard | Cadastra ou atualiza um produto |
| `DELETE` | `/produto/{codigo}` | Dashboard | Exclui o cadastro e preserva as leituras anteriores |
| `GET` | `/produto/{codigo}/sugestao` | Dashboard | Consulta os catálogos e retorna a sugestão e as fontes |
| `GET` | `/produto/{codigo}/identificar-ia` | Dashboard | Consulta os catálogos e usa o Groq como alternativa, se habilitado |
| `GET` | `/leituras?limit=25&offset=0` | Dashboard | Lista as tentativas, da mais recente para a mais antiga |
| `GET` | `/events/estoque` | ESP32 ou dashboard | Acompanha os eventos de estoque e de leitura |

O PUT exige a chave exclusiva `API_KEY_ESP32` e o cabeçalho `X-ESP32-ID` igual ao único `ESP32_DEVICE_ID` configurado no servidor. No Render, uploads por Wi-Fi também exigem esse par. A chave do visualizador tem acesso somente ao upload. O ID identifica o registro da placa e a chave autentica o cliente. Se a chave for copiada, o par pode ser reproduzido. Em caso de perda da placa ou vazamento, troque a chave no servidor e no firmware.

`POST /upload` aceita imagens de até `MAX_UPLOAD_MB` (5 MB por padrão). Repetições com a mesma `sessao` retornam o resultado persistido. Clientes legados podem omitir `sessao`, e cada upload recebido é tratado como uma nova tentativa. Um produto contado retorna `acao: "contado"`, inclusive no cadastro automático. Um código conhecido pela leitura que ainda exige cadastro retorna `acao: "erro"` e `motivo: "nao_cadastrado"`. Falhas de leitura podem retornar `motivo: "sem_codigo"`, `"ambiguo"`, `"nao_suportado"`, `"imagem_invalida"` ou `"erro_leitura"`.

`GET /leituras` retorna uma lista JSON, com `limit` de 1 a 100 e `offset` a partir de zero. A lista inclui a data, o código e o produto quando identificados, o resultado e a quantidade após a leitura. Cadastros automáticos aparecem com `acao: "cadastrado_automaticamente"`.

As rotas `/produto/{codigo}` aceitam de 8 a 14 dígitos ASCII e devolvem `400` quando o formato é inválido. Consultas externas exigem GTIN de 8, 12, 13 ou 14 dígitos com dígito verificador válido. O SQLite preserva os dados existentes ao acrescentar foto, origem e histórico. Registros legados com código fora do formato são omitidos do estoque da API até a correção pelo proprietário dos dados.

### Catálogos e busca com IA

A consulta combina Open Food Facts e UPCitemdb. Para incluir o Cosmos, informe `COSMOS_API_TOKEN` e `COSMOS_USER_AGENT`, disponíveis no portal do provedor. Os catálogos só geram uma sugestão quando o GTIN retornado corresponde ao código solicitado.

Configure `GROQ_API_KEY` para habilitar a etapa opcional de IA. `PRODUTO_LOOKUP_ATIVO` controla as consultas externas, `PRODUTO_LOOKUP_GROQ` controla a etapa da IA e `PRODUTO_LOOKUP_TIMEOUT_S` define o orçamento de tempo do reconhecimento automático. O Groq usa apenas os trechos de resultados públicos que mencionam o código. `GROQ_MODEL` e `GROQ_API_URL` permitem configurar o modelo e o endpoint. Com o tempo de consulta limitado, códigos não identificados seguem para o formulário manual, inclusive quando a fonte está indisponível.

As duas rotas `GET` retornam `encontrado`, `status` e o estado de cada fonte. Uma resposta encontrada inclui nome e origem, com marca, conteúdo e foto quando disponíveis. Para aplicar uma sugestão aberta pelo formulário, confirme o cadastro no painel.

### Eventos em tempo real

| Evento SSE | O que sinaliza |
|---|---|
| `estoque-update` | Produto incrementado, cadastrado automaticamente, atualizado ou removido |
| `produto-identificando` | Busca automática iniciada para o código |
| `produto-identificado` | Produto identificado e cadastrado automaticamente |
| `produto-nao-identificado` | Busca automática encerrada sem resultado |
| `produto-nao-cadastrado` | Busca automática encerrada sem identificação para o código |
| `leitura-registrada` | Nova tentativa no histórico, incluindo falhas de leitura |

O servidor envia um comentário inicial e pings a cada 15 segundos. O limite é de oito conexões por IP com chave de dashboard e uma por IP para os demais clientes. O painel conecta a `/api/events/estoque` no próprio servidor, que encaminha os eventos e autentica a consulta à API. Se a transmissão estiver indisponível, o painel consulta estoque e histórico periodicamente.

```bash
curl -N -H "X-API-Key: SUA_CHAVE_DASHBOARD" http://localhost:8000/events/estoque
```

## Câmera e ferramentas locais

### Firmware ESP32-S3-CAM

Copie `firmware/secrets.h.example` para `firmware/secrets.h` e defina a URL completa de `/upload` e a chave `API_KEY_ESP32`. O exemplo aponta para a API pública. Para a API no seu computador, use o IP dele na rede local, como `http://192.168.1.10:8000/upload`. Em HTTPS, configure o certificado raiz da cadeia usada pela API.

Compile `firmware/esp32_cam.ino` com ArduinoJson 7 e WiFiManager. Conecte o botão entre o GPIO 42 e GND e grave o firmware na placa. Quando a placa precisar configurar o Wi-Fi, conecte-se à rede `ESP32-CAM-Setup` e abra <http://192.168.4.1>. A saída serial usa 921600 baud. Feche o monitor serial antes de abrir outro programa que usa a porta.

No monitor serial, envie `ID` seguido de uma quebra de linha e copie os 12 caracteres após `ESP32_ID|` para `ESP32_DEVICE_ID` no ambiente da API. Para substituir a placa, cadastre o novo ID e troque a chave dedicada.

### Prévia pelo USB

A prévia `visualizador_camera.py` envia `FOTO` pela serial e mostra as imagens no navegador. As imagens ficam em memória e a prévia não envia uploads. O botão físico continua responsável pelo registro via Wi-Fi.

```bash
python3 -m serial.tools.list_ports
python3 visualizador_camera.py --porta /dev/ttyACM0
```

Abra <http://127.0.0.1:5001>. Use a porta informada pelo sistema, como `COM3` no Windows ou uma porta `/dev/cu.usbmodem*` no macOS. `--porta-http` altera a porta local, e `--baud` deve corresponder ao firmware. A prévia também pode ser consultada em `/frame` (último JPEG) e `/status` (estado da captura).

### Captura em rajada pelo USB

Use `visualizador.py` para alternar o botão físico para a captura por USB. O
visualizador solicita até cinco fotos, procura duas leituras iguais e envia
apenas a foto selecionada à API com um identificador de sessão. O botão da
página também inicia a captura. Enquanto esse programa está conectado, o
botão físico dispara a rajada via USB. Fechar o programa devolve o botão ao
modo Wi-Fi. Se o programa perder a conexão abruptamente, a placa volta ao
Wi-Fi após 30 segundos. Apenas o comando `MODO_USB` renova esse prazo.
A prévia `FOTO` não ativa nem mantém o modo USB.

```bash
python3 visualizador.py --porta /dev/ttyACM0
```

Abra <http://127.0.0.1:8090>. O visualizador usa `API_KEY_VISUALIZADOR` e a URL de
upload da variável `API_URL`, com padrão `http://127.0.0.1:8000/upload`.
As imagens das rajadas ficam por padrão em `generated/fotos/`. Feche a
prévia USB e o monitor serial antes de abrir o visualizador de rajada.

Para salvar três fotos de teste sem alterar o modo do botão nem enviar à API,
rode `python3 capturar_fotos.py 3 --porta /dev/ttyACM0`. A pasta padrão é
`generated/fotos-teste/`. Os dois scripts aceitam `ESP32_SERIAL_PORT` e
`ESP32_SERIAL_BAUD`.

### Simulação sem hardware

```bash
python3 simular_esp32.py imagens/miojo.jpg
```

O simulador usa o mesmo formato multipart do firmware. Por padrão, inicia uma API local temporária na porta 8000 com o produto da imagem de exemplo. Use `--porta 8001` se a porta estiver ocupada, ou teste uma API em execução:

```bash
python3 simular_esp32.py imagens/miojo.jpg \
  --url http://localhost:8000/upload
```

O simulador usa `API_KEY_VISUALIZADOR` para a API externa. Para um código que continuar sem cadastro, `--cadastrar --nome "Nome do produto"` usa `API_KEY_DASHBOARD` no `POST` do produto e simula uma nova captura. Em uma API existente, os uploads e o cadastro modificam o estoque dessa API.

### Scripts locais

Use Python 3.10 ou superior e instale `zbar` (`brew install zbar` no macOS ou `sudo apt install libzbar0` no Debian/Ubuntu). Instale as dependências antes de rodar os scripts.

```bash
pip install -r requirements.txt
python3 registro.py imagens/miojo.jpg
python3 leitor_gemini.py imagens/miojo.jpg
python3 leitor_groq.py imagens/miojo.jpg
python3 consulta_ean_imagem.py imagens/miojo.jpg
python3 consulta_ean.py
```

Os leitores de estoque em terminal usam `despensa.db` na raiz. Para Gemini e busca de imagens, configure as chaves opcionais `GEMINI_API_KEY`, `GOOGLE_CSE_KEY` e `GOOGLE_CSE_CX`. `SI5_API_TOKEN` e `SI5_API_URL` controlam a consulta opcional à SI5 nos scripts de EAN.

`recebe_foto.py` é o receptor serial legado de firmwares que enviam fotos espontaneamente e cadastra no banco local. Para a prévia com o firmware atual, use `visualizador_camera.py`. `servidor_scanner.py` oferece um scanner legado em `/scan`, na porta 5000, sem autenticação. Reserve-o para desenvolvimento em rede confiável.

## Testes

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
python3 -m pytest tests -q
```

Os testes usam SQLite temporário e respostas simuladas dos provedores. A suíte SSE abre um servidor HTTP local. A indicação de `tests` evita coletar os caches e ambientes em `generated/`. Mantenha `.env`, `firmware/secrets.h`, bancos de trabalho e seus arquivos auxiliares fora dos commits.
