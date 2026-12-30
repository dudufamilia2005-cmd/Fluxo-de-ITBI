# Fluxo de ITBI

Acompanhamento das guias de ITBI entre os cartórios e a Prefeitura de Morrinhos/GO. Cada pessoa entra com o próprio usuário, e tudo o que faz fica no
histórico da guia, com nome e hora.

## O caminho de uma guia

| Etapa | Quem age | O que acontece |
|---|---|---|
| Enviada | Cartório | Anexa o PDF da guia. Ainda pode excluir. |
| Em análise | Prefeitura | Confirmou o recebimento. Daqui em diante, só cancelamento com motivo. |
| Aguardando pagamento | Prefeitura | Informou o valor avaliado e anexou a guia assinada. Falta o comprovante. |
| Pronta para concluir | Cartório | O comprovante do DUAM chegou, por qualquer um dos lados. |
| Concluída | Cartório | Conferiu o comprovante. A guia não muda mais. |

Cada etapa pede uma coisa só. O comprovante, por exemplo, só pode ser anexado em
"Aguardando pagamento". Se algo vier errado, o cartório devolve a guia à fase
anterior, com o motivo, e a prefeitura refaz o envio.

A guia é identificada pelo número do protocolo e tem um tipo de serviço:
escritura, contrato ou apenas avaliação. A de avaliação não tem cobrança, então
pula "Aguardando pagamento" e fica pronta sem comprovante.

## Experimentar na própria máquina

Precisa do Python 3.14. Dois cliques em `Fluxo de ITBI.bat` abrem o sistema no
navegador. Para começar com usuários fictícios, uma vez só:

```
.venv\Scripts\python.exe manage.py semeia_teste
```

Os usuários e a senha de teste estão em
`guias/management/commands/semeia_teste.py`.

O sistema local atende apenas esta máquina e não tem backup: só dados fictícios.

## Demonstração no Vercel

Basta importar o repositório. Sem banco conectado, o site sobe com os usuários
fictícios de `semeia_teste.py` e sem guias. O que for feito ali fica num cache do
Vercel, que pode apagá-lo a qualquer momento, e a senha é pública: **nada de guia real**.

## Uso real no Vercel

O banco e os PDFs ficam no Supabase, porque o Vercel não tem disco. Uma vez só:

1. No projeto do Vercel, em **Storage**, criar um banco **Supabase** na região de
   **São Paulo** e conectá-lo ao projeto. As variáveis dele entram sozinhas.
2. Em **Settings > Environment Variables**, criar, para *Production*:
   - `ITBI_ADMIN_USUARIO`: o login do usuário mestre.
   - `ITBI_ADMIN_SENHA`: a senha provisória dele, com 10 caracteres ou mais e que
     não seja só de números. Será trocada no primeiro acesso.
3. Em **Deployments**, refazer a publicação (*Redeploy*).

A publicação cria as tabelas, o local privado dos PDFs e o administrador. Se algo
faltar, ela falha e o registro (*Build Logs*) diz qual variável. Depois do primeiro
acesso, `ITBI_ADMIN_USUARIO` e `ITBI_ADMIN_SENHA` podem ser apagadas.

Domínio próprio vai na variável `ITBI_HOSTS`.

No Vercel, cada envio aceita até 4 MB somando os arquivos; local, 15 MB por arquivo.

## Instituições e usuários

Cada usuário pertence a uma instituição. Os cartórios enviam e concluem guias; as
demais (a Prefeitura) recebem e avaliam. Um cartório não vê as guias do outro.

Em **Usuários**, o usuário mestre escolhe a instituição, ou cadastra uma nova, e só
então vê e cadastra os usuários dela. Os outros administradores vão direto para a
própria instituição e não enxergam as demais.

Também em **Usuários**, o quadro **Usuários Mestre** mostra quem são e permite nomear
colegas do mesmo cartório, ou tirá-los. Só os mestres veem esse quadro.

O mestre também exclui instituições, com duas confirmações: a senha dele e a palavra
"Excluir". Os usuários dela perdem o acesso; as guias ficam para a outra ponta.

A senha criada ali é provisória e aparece uma vez; a pessoa escolhe a definitiva no
primeiro acesso.

Local, sem os dados fictícios, o usuário mestre nasce por comando:

```
.venv\Scripts\python.exe manage.py cria_administrador
```

## Testes

```
.venv\Scripts\python.exe manage.py test
```

## Consulta de protocolos na Tri7 v2

Na tela de envio, digite o protocolo do Livro 1 e use **Buscar na Tri7** ou Enter.
Selecione a matrícula quando houver várias. Confira as partes e o serviço antes de enviar.
O valor declarado e o PDF são manuais. A consulta não grava a guia.

No primeiro uso, um administrador do cartório abre **Conexão**, informa o endereço
HTTPS da API v2, Client ID e Client Secret e escolhe **Testar e conectar**. Use o
endereço base fornecido pela Tri7, sem o caminho /v1. A autenticação valida a conta.
A consulta ao Livro 1 também depende das permissões concedidas pela Tri7.

A conexão vale para todos os usuários desse cartório. Para trocar a conta, abra
**Alterar conexão**. **Desconectar** apaga as credenciais. Na demonstração, o menu **Conexão** abre a tela de envio para qualquer usuário
do cartório. A autenticação usa o segredo uma vez e mantém só o token de acesso
na memória da página até desconectar, sair ou recarregar. A busca consulta a API
real. Use protocolos de teste, pois guias enviadas na demonstração são compartilhadas.
As credenciais ficam criptografadas no banco com chave derivada da SECRET_KEY do
Django. Ao trocar essa chave, reconecte a conta. A aplicação não lê o .env do Sync.
