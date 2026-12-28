# Fluxo de ITBI

Sistema Django (Python 3.14) para o fluxo de guias de ITBI entre cartório e
prefeitura. O README explica o caminho da guia e como rodar.

**O repositório é público.** Banco, anexos e chave moram em `dados/`, ignorada
pelo git. Nada de dado real, PDF de guia ou senha verdadeira em código, teste ou
exemplo.

## Onde mexer

- `guias/fluxo.py`: as regras. Toda mudança de etapa passa por ali, que confere o
  órgão, trava a guia, relê a etapa e registra o histórico. View nenhuma altera
  `etapa` diretamente.
- `guias/views.py`, `visiveis()`: o que cada órgão enxerga. Toda busca de guia ou
  de anexo parte dela.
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
- Quem administra quem é escolhido no cadastro (`Poder`), e não decorre do órgão.
  Ninguém concede poder maior que o seu, nem mexe em quem pode mais
  (`Usuario.pode_administrar`); sem isso, redefinir uma senha seria promoção.
- Três tipos de serviço (`Servico`). O "apenas para avaliação" é sem cobrança.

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

- **Demonstração** (`DEMO`): Vercel sem `POSTGRES_URL`. Cada instância semeia um
  SQLite na pasta temporária (`guias/demonstracao.py`); a sessão vai no cookie e o
  hash tem sal fixo, para o login valer em todas. Só nela senha errada não bloqueia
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

- Backup do banco e dos anexos, prazo de guarda e o ajuste com a prefeitura sobre
  dados pessoais (LGPD).
- Conferir se os planos contratados do Vercel e do Supabase admitem este uso.
