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
- A hospedagem está em aberto.
- A guia é chamada pelo número do protocolo, obrigatório; o `pk` só aparece no
  endereço da página. O protocolo pode repetir (mais de um imóvel no mesmo título).
- Três tipos de serviço (`Servico`). O "apenas para avaliação" é sem cobrança.

## Decisões de desenho

- Excluir não apaga: a guia some para a prefeitura e fica, com histórico e anexos,
  para o cartório. Anexo substituído também permanece.
- A etapa decorre do que a guia já tem (`_reavalia`), e não de um botão "avançar".
- O CPF não é campo: já está no PDF, e o sistema não precisa dele para funcionar.
- Guia só para avaliação (`Guia.cobra` falso) não espera pagamento: fica pronta com
  valor avaliado e guia assinada, e recusa imposto e comprovante.
- Isenção ou imunidade: a declaração entra no lugar do comprovante.
- O tipo do anexo é conferido pelo conteúdo, e ele só sai pela view com login.

## Antes de publicar

- Banco de verdade: configurar em `DATABASES`. `select_for_update` não tem efeito
  no SQLite, onde quem trava é `transaction_mode: IMMEDIATE`; no Postgres ele passa
  a valer sozinho.
- Anexos em armazenamento privado: trocar `STORAGES`. No Vercel não há disco, e o
  corpo da requisição é limitado a poucos megabytes, abaixo dos 15 MB aceitos aqui:
  o envio teria de ir direto do navegador ao armazenamento.
- Arquivos estáticos: hoje quem os serve é o `runserver`.
- Definir `ITBI_PRODUCAO=1`, `ITBI_SECRET_KEY` e `ITBI_HOSTS`; rodar
  `manage.py check --deploy`.
- Backup, prazo de guarda e o ajuste com a prefeitura sobre dados pessoais (LGPD).
