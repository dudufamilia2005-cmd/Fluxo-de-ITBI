# Fluxo de ITBI

Acompanhamento das guias de ITBI entre o Cartório do 1º Ofício de Morrinhos/GO e
a Prefeitura. Cada pessoa entra com o próprio usuário, e tudo o que faz fica no
histórico da guia, com nome e hora.

## O caminho de uma guia

| Etapa | Quem age | O que acontece |
|---|---|---|
| Enviada | Cartório | Anexa o PDF da guia. Ainda pode excluir. |
| Em análise | Prefeitura | Confirmou o recebimento. Daqui em diante, só cancelamento com motivo. |
| Aguardando pagamento | Prefeitura | Informou o valor avaliado e anexou a guia assinada. |
| Pronta para concluir | Cartório | O comprovante do DUAM chegou, por qualquer um dos lados. |
| Concluída | Cartório | Conferiu o comprovante. A guia não muda mais. |

A prefeitura pode devolver tudo de uma vez ou aos poucos, em qualquer ordem.

A guia é identificada pelo número do protocolo e tem um tipo de serviço:
escritura, contrato ou apenas avaliação. A de avaliação não tem cobrança, então
pula "Aguardando pagamento" e fica pronta sem comprovante.

## Experimentar na própria máquina

Precisa do Python 3.14. Dois cliques em `Fluxo de ITBI.bat` abrem o sistema no
navegador. Para começar com usuários e guias fictícios, uma vez só:

```
.venv\Scripts\python.exe manage.py semeia_teste
```

Os usuários e a senha de teste estão em
`guias/management/commands/semeia_teste.py`.

**Só dados fictícios por enquanto.** O sistema local atende apenas esta máquina,
não tem backup, e a hospedagem ainda não foi decidida.

## Usuários

Cada órgão administra os seus, na tela **Usuários**. A senha criada ali é
provisória e aparece uma vez; a pessoa escolhe a definitiva no primeiro acesso.
O primeiro administrador de cada órgão nasce por comando:

```
.venv\Scripts\python.exe manage.py cria_administrador cartorio
.venv\Scripts\python.exe manage.py cria_administrador prefeitura
```

## Testes

```
.venv\Scripts\python.exe manage.py test
```
