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

O cadastro, a edição manual e a exportação funcionam offline. Para usar as análises com IA, informe sua própria chave do Gemini em **Configurações**. Ao solicitar uma análise, o sistema envia ao serviço o conteúdo necessário dos documentos selecionados.

## Executar os testes

```console
python -m unittest discover -s testes -v
```

Os testes usam dados temporários e funcionam sem uma chave do Gemini.
