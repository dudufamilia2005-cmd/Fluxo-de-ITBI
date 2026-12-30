# Fluxo de ITBI

Sistema Django (Python 3.14) para o fluxo de guias de ITBI entre cartórios e
prefeitura. O README explica o caminho da guia e como rodar.

**O repositório é público.** Banco, anexos e chave moram em `dados/`, ignorada
pelo git. Nada de dado real, PDF de guia ou senha verdadeira em código, teste ou
exemplo.

**Mais de uma pessoa publica aqui.** Antes de qualquer alteração, e de novo antes do
push: `git fetch`, ler os commits novos de `origin/main` e trazê-los.

## Onde mexer

- `guias/fluxo.py`: as regras. Toda mudança de etapa passa por ali, que confere a
  instituição, trava a guia, relê a etapa e registra o histórico. View nenhuma altera
  `etapa` diretamente.
- `guias/views.py`, `visiveis()`: o que cada instituição enxerga. Toda busca de guia ou
  de anexo parte dela.
- `guias/formatos.py`: CNPJ, CNS e milhar. O `app.js` repete as regras só para a
  pessoa ver o número formatado enquanto digita; mudou num, muda no outro.
- `guias/tests.py`: rodar antes de confiar em qualquer mudança.

## Decisões da serventia (28/12/2026)

- A prefeitura devolve valor avaliado, guia assinada e comprovante do DUAM. O
  boleto não passa pelo sistema.
- Quem conclui é o cartório, e só com o comprovante anexado.
- O cartório exclui até a prefeitura confirmar o recebimento; depois, só cancela,
  com motivo.
- Hospedagem no Vercel. Banco e anexos no Supabase, escolhido por não haver disco lá.
- A guia é chamada pelo número do protocolo, obrigatório; o `pk` só aparece no
  endereço da página. O protocolo pode repetir (mais de um imóvel no mesmo título).
- Três tipos de serviço (`Servico`). O "apenas para avaliação" é sem cobrança.

## Instituições (decisão da serventia, 29/12/2026)

- Há mais de um cartório. Todo usuário é de uma `Instituicao`, e o tipo dela diz o
  lado: "Cartórios" enviam e concluem; "Outros" (a prefeitura) recebem e avaliam.
- O usuário mestre administra os usuários de todas e cadastra instituições. Os demais
  administradores só alcançam a própria. Quem não é mestre não mexe em um
  (`Usuario.pode_administrar`); sem isso, redefinir a senha dele seria promoção.
- Pode haver vários mestres, todos do cartório original: um mestre nomeia e tira os
  colegas da própria instituição (`nomeia_mestres`; decisão da serventia, 30/12/2026,
  "pelo menos agora no início"). Ninguém tira a si mesmo, para sempre sobrar um.
- A guia tem `cartorio` e `destino`, e só essas duas instituições a veem. O mestre não
  é exceção: administra usuários, não lê a guia de outro cartório.
- O destino só aparece no formulário quando há mais de uma instituição em "Outros".
- As duas primeiras nascem na migração 0006, sem CNPJ nem CNS; o mestre os completa.
- Excluir usuário: só depois de desativado. Quem nunca mexeu em guia é apagado; dos
  outros o cadastro fica, com `excluido`, porque o histórico das guias aponta para ele.
- Excluir instituição: só o mestre, com a senha e depois a palavra "Excluir". Sem guia,
  apaga; com guia, fica `excluida`, porque a guia também é da outra ponta. Os usuários
  e a conexão da Tri7 saem nos dois casos. A do mestre não se exclui.
- CNS tem 6 dígitos (`00.000-0`), conforme os Provimentos CN/CNJ 218 e 242/2026. O
  pedido falava em `xx.xxx-xx`. CNPJ aceita letras, como os emitidos desde julho/2026.
- Não se conferem os dígitos verificadores, só o tamanho.
- Protocolo e matrícula só aceitam número (decisão da serventia), com o ponto posto
  pelo sistema. A inscrição municipal que já vier pontuada, ou com letra, fica como a
  prefeitura a escreve.

## Decisões de desenho

- Excluir não apaga: a guia some para a prefeitura e fica, com histórico e anexos,
  para o cartório. Anexo substituído também permanece.
- Cada etapa pede uma coisa só, e recebê-la avança a guia (decisão da serventia):
  avaliação com guia assinada em "recebida", comprovante em "avaliada". Antes tudo
  cabia em qualquer ordem, e o comprovante adiantado deixava a guia parada, muda.
- O CPF não é campo: já está no PDF, e o sistema não precisa dele para funcionar.
- Guia só para avaliação (`Guia.cobra` falso) não espera pagamento: fica pronta com
  valor avaliado e guia assinada, e recusa imposto e comprovante.
- Correção (`fluxo.volta`): só o cartório, uma fase por vez, com motivo. O documento
  devolvido fica como "sem efeito"; concluída não volta.
- Isenção ou imunidade: a declaração entra no lugar do comprovante.
- O tipo do anexo é conferido pelo conteúdo, e ele só sai pela view com login.

## Na nuvem

- **Demonstração** (`DEMO`): Vercel sem `POSTGRES_URL`. Cada instância tem um
  SQLite na pasta temporária, e o Runtime Cache do Vercel o mantém igual em todas
  (`guias/demonstracao.py`); sem isso, usuário criado numa não entrava na outra. O
  cabeçalho `X-Demonstracao` mostra a cópia que atendeu e a versão do estado. A sessão
  vai no cookie e o hash tem sal fixo, para o login valer mesmo se o cache falhar. Só nela senha errada não bloqueia
  o usuário (decisão do cartório, 28/12/2026). Conectar o Supabase a desliga.
- O mesmo código roda local e no Vercel. Em `config/settings.py`, `NUVEM` liga as
  travas de HTTPS e desliga o DEBUG diante de qualquer variável de nuvem; `PRODUCAO`
  liga também Postgres e Storage.
- `prepara_nuvem` roda a cada publicação de produção (`vercel.json`): migra, liga o
  RLS nas tabelas, porque o Supabase publica o esquema `public` numa API, cria o
  bucket privado e o primeiro administrador. Pode rodar de novo sem efeito.
- Migração precisa conviver com a versão anterior do código, que segue no ar até a
  publicação terminar.
- O limite de 4 MB vem do Vercel (4,5 MB por requisição). Para passar disso, o
  navegador teria de enviar direto ao Storage, por URL assinada.
- `select_for_update` só trava no Postgres; no SQLite quem trava é o
  `transaction_mode: IMMEDIATE`.

## Antes do uso real

- Rodar as migrações 0003 a 0007 num Postgres: até aqui só foram testadas no SQLite.
- Backup do banco e dos anexos, prazo de guarda e o ajuste com a prefeitura sobre
  dados pessoais (LGPD).
- Conferir se os planos contratados do Vercel e do Supabase admitem este uso.
