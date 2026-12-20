# Cérebro de Licitações

[![Status dos testes](https://github.com/Fabi-gif/cerebro-de-licitacoes/actions/workflows/validar.yml/badge.svg?branch=main)](https://github.com/Fabi-gif/cerebro-de-licitacoes/actions/workflows/validar.yml)

**[Abrir o painel de demonstração](https://cerebro-de-licitacoes.fabieana.chatgpt.site)**

Teste pelo navegador com um pregão fictício. Você pode cadastrar outro pregão, editar o kit e gerar a planilha de preços. Cada aba começa com dados próprios e volta ao exemplo inicial ao recarregar. Para fazer a triagem e a auditoria online, informe sua própria chave do Google AI Studio em **Configurações**. A chave fica na aba e os documentos selecionados são enviados ao Google mediante confirmação.

Painel local para acompanhar pregões eletrônicos, da leitura do edital à montagem da proposta. O sistema reúne prazos, anexos, requisitos técnicos e custos de cada processo em um só lugar.

![Painel com um pregão fictício aguardando decisão](docs/painel.png)

## Como surgiu a ideia

Na V2 Integradora de Soluções, nossa equipe levava, em média, de dois a três dias só para ler os arquivos de um novo edital. Em alguns pregões, recebíamos mais de um documento com 300 páginas cada. Quando uma especificação do edital divergia da que aparecia em um anexo, precisávamos localizar os dois trechos e entender o que aquela diferença mudava na proposta.

Foi dessa rotina que nasceu o Cérebro de Licitações. Criei o protótipo para facilitar a comparação entre o edital e os anexos e reunir os pontos que a equipe precisava revisar antes de decidir se participaria do pregão.

## Do edital à proposta

1. Cadastre um pregão e anexe o edital e os documentos de referência.
2. Use a triagem para consultar prazos, itens e regras de participação. Revise as informações extraídas antes de decidir se vai participar.
3. Confira os requisitos, monte o kit de equipamentos e informe os custos.
4. Defina o acréscimo sobre o custo e exporte a planilha de preços em Excel.

As regras iniciais e os dados da captura de tela são fictícios. Você pode cadastrar seus próprios critérios na tela **Regras**.

## Executar no Windows

Baixe e extraia o projeto ou clone o repositório. Com o Python 3.12 instalado, abra um terminal na pasta que contém `iniciar.py` e execute:

```console
python iniciar.py
```

O painel abre no navegador. Mantenha o terminal aberto durante o uso. O projeto usa a biblioteca padrão do Python e armazena o histórico localmente em SQLite, na pasta `data/`.

Para atualizar uma instalação existente, siga o [guia de atualização](LEIA-ME.txt). Preserve a pasta `data/` na mesma localização para manter o histórico e os anexos.

## Privacidade no painel local · v8.1

- **Somente local** em **Configurações** bloqueia novas chamadas ao Google. É possível cadastrar pregões, editar o kit e exportar o Excel nesse modo. A opção fica salva após fechar o programa.
- **Análises com IA** pedem confirmação por operação. A triagem ao cadastrar começa desmarcada. O aviso identifica os dados da tarefa, que podem incluir PDFs completos com metadados, conteúdo de planilhas, preços, regras, catálogo e lições. Cancelar preserva o cadastro. A autorização vale para as tentativas da mesma operação. O teste de conexão e a detecção de modelos não enviam documentos.
- **Chave do Gemini** salva pelo painel no Windows usa [DPAPI por usuário](https://learn.microsoft.com/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata). O programa verifica a leitura antes de migrar uma chave antiga. Se a migração falhar, preserva o registro anterior, bloqueia seu uso e avisa no painel. Fora do Windows, novas chaves digitadas ficam na memória até fechar o programa.
- **Variável de ambiente** `GEMINI_API_KEY` continua aceita. O programa não copia a variável para o banco. Se ela vier de um arquivo `.env`, o arquivo original ainda contém o valor em texto legível.
- **Arquivos privados** permanecem sob sua responsabilidade. A proteção da chave não cifra o banco inteiro, os documentos nem os backups. O [arquivo de exclusões do Git](.gitignore) ajuda a evitar a inclusão acidental de planilhas, arquivos compactados e anexos. Confira a lista antes de publicar. Arquivos já rastreados exigem revisão separada.

Os caminhos internos dos anexos e planilhas ficam no servidor local. O navegador recebe os nomes e usa a ação de download. O painel é de uso local e deve permanecer em `127.0.0.1`.

## Executar os testes

```console
python -m unittest discover -s testes -v
```

Os testes usam dados temporários e funcionam sem uma chave do Gemini.
