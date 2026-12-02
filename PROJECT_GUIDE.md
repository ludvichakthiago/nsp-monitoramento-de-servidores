# NSP · Central de Monitoramento

Portal de monitoramento de servidores Linux e Windows, firewalls pfSense por SNMP e máquinas virtuais do VirtualBox.

## Recursos

- CPU, RAM, discos, rede, disponibilidade e histórico de sete dias.
- Alertas agrupados por equipamento, com opção de ignorar por prazo definido.
- Autenticação pelo Active Directory e autorização por grupo administrativo.
- Consulta de impressoras e filas; ações administrativas autenticadas para limpeza de uma fila e reinício de serviços permitidos.
- Monitoramento de memória de serviços Windows, incluindo o Vivace Backend.
- Consulta de tamanho dos bancos PostgreSQL configurados.
- Temas Claro, Azul e Preto, além de rotação automática dos equipamentos.

## Componentes

O hub utiliza Flask e Gunicorn atrás do Nginx. O coletor grava métricas em SQLite e executa separadamente da API. Agentes Windows utilizam Waitress. A integração VirtualBox consulta um coletor restrito por SSH; a integração pfSense utiliza SNMP.

## Instalação e configuração

Consulte os guias específicos antes de instalar ou atualizar:

- [Instalação do hub Linux](LEIA-ME.md)
- [Agentes Windows](deploy/HUB-WINDOWS.md)
- [Login pelo Active Directory](deploy/LOGIN-AD.md)
- [Firewalls por SNMP](deploy/HUB-SNMP.md)
- [VirtualBox](deploy/HUB-VIRTUALBOX.md)
- [Serviços Windows](deploy/ATUALIZAR-SERVICOS.md)
- [Controle de impressão](deploy/CONTROLE-IMPRESSAO.md)

Os exemplos em `deploy/` precisam ser ajustados ao ambiente. Credenciais LDAP, comunidades SNMP, chaves SSH, segredos de sessão e chaves de ações administrativas devem permanecer na configuração local, fora do Git. A configuração inicial do guia Linux é anterior aos módulos de autenticação e controle: siga também os respectivos guias para ativá-los com as restrições necessárias.

Requisitos Python estão em `requirements.txt` (hub) e `requirements-windows.txt` (agentes). Os testes JavaScript usam o executor nativo do Node.js.

## Testes

Em um ambiente Python com as dependências instaladas:

```sh
python -m unittest discover -s tests -q
node --test tests/dashboard.test.js tests/health.test.js tests/alert-store.test.js tests/appearance.test.js
```

## Publicação

Este repositório contém código, testes, recursos visuais e exemplos de implantação. Bancos, logs, dependências instaladas e arquivos ZIP gerados não são versionados. Atualizar o GitHub não implanta automaticamente alterações nos servidores.
