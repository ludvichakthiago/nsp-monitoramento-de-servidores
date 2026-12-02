# 📊 Central de Monitoramento

**Uma visão centralizada da saúde de servidores e serviços.**

![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white) ![Flask](https://img.shields.io/badge/Flask-000000?logo=flask&logoColor=white) ![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)

Painel web para acompanhar infraestrutura Linux e Windows, consultar métricas históricas e identificar problemas em equipamentos e serviços. Integra agentes Windows, firewalls pfSense por SNMP e máquinas virtuais do VirtualBox.

> **Exemplo público:** equipamentos, endereços e configurações são fictícios. Não acompanha servidores reais, bancos de métricas ou credenciais.

## ✨ Recursos

- CPU, memória, discos, interfaces de rede, disponibilidade e uptime.
- Histórico com retenção de sete dias.
- Alertas agrupados por equipamento, com opção de ignorar por período.
- Monitoramento de serviços Windows e memória de processos configurados.
- Consulta de impressoras e filas de impressão.
- Ações administrativas autenticadas para filas e serviços permitidos.
- Consulta do tamanho de bancos PostgreSQL, quando configurada.
- Login pelo Active Directory e autorização por grupo administrativo.
- Temas Claro, Azul e Preto e rotação automática dos equipamentos.

## 🧩 Arquitetura

```mermaid
flowchart LR
    L[Linux · psutil] --> C[Coletor independente]
    W[Agentes Windows] --> C
    F[pfSense · SNMP] --> C
    V[VirtualBox · SSH] --> C
    C --> D[(SQLite · métricas)]
    D --> A[Flask / Gunicorn]
    A --> N[Nginx]
    N --> U[Painel no navegador]
```

O **coletor** recolhe métricas em um processo separado. O **hub web** consulta os dados persistidos e atende o painel. Cada integração é habilitada conforme a infraestrutura; não é necessário configurar todas para começar.

Os controles administrativos são módulos adicionais com autenticação e restrições próprias. Seus guias complementam a instalação inicial do hub.

## 🛠️ Tecnologias

| Componente | Tecnologia | Uso |
| --- | --- | --- |
| Aplicação web | Flask, HTML, CSS e JavaScript | API e painel |
| Coleta local | Python + `psutil` | CPU, memória, discos, rede e processos |
| Persistência | SQLite | Histórico de métricas |
| Bancos monitorados | PostgreSQL + `psycopg` | Consulta opcional do tamanho dos bancos |
| Identidade | `ldap3` / Active Directory | Login e autorização |
| Hub Linux | Gunicorn, Nginx e systemd | Execução e supervisão |
| Agentes Windows | Waitress | Disponibilização das métricas |
| Integrações | SNMP e SSH | pfSense e VirtualBox |
| Testes | `unittest` e Node.js | Backend e lógica da interface |

### Banco de dados

**SQLite é o banco próprio do monitoramento**, independente dos bancos das aplicações monitoradas. O caminho é configurável por `MONITOR_DB_PATH`.

**PostgreSQL é uma integração opcional de consulta**, não uma dependência para armazenar o histórico do painel. Essa consulta exige uma conta com as permissões necessárias. Bancos, logs e configurações locais ficam fora do Git.

## 🚀 Instalação

O hub foi preparado para Linux; os agentes Windows possuem instalação separada. Ajuste os exemplos antes de ativar os serviços:

1. [Instalar o hub Linux](LEIA-ME.md).
2. [Configurar o login pelo Active Directory](deploy/LOGIN-AD.md).
3. [Adicionar agentes Windows](deploy/HUB-WINDOWS.md), se necessário.
4. Habilitar os módulos desejados: [SNMP](deploy/HUB-SNMP.md), [VirtualBox](deploy/HUB-VIRTUALBOX.md), [serviços](deploy/ATUALIZAR-SERVICOS.md) e [impressão](deploy/CONTROLE-IMPRESSAO.md).

O guia Linux descreve a base do hub. Leia também os guias de autenticação e dos controles que pretende habilitar. Não há demonstração hospedada ou equipamentos reais disponíveis para conexão.

## 📁 Organização

```text
app.py                      Aplicação web e rotas
collector.py                Processo de coleta
monitor_core.py             Persistência e funções compartilhadas
windows_agent.py            Agente Windows
auth.py / ad_directory.py   Autenticação e diretório
snmp_monitor.py             Integração com firewalls
virtualbox_monitor.py       Integração com máquinas virtuais
static/ + templates/        Interface web
deploy/                     Serviços e exemplos de configuração
tests/                      Testes Python e JavaScript
```

## ✅ Testes

Instale as dependências de `requirements.txt` em um ambiente virtual. Depois execute:

```sh
python -m unittest discover -s tests -q
```

```sh
node --test tests/dashboard.test.js tests/health.test.js tests/alert-store.test.js tests/appearance.test.js
```

## 📚 Documentação

- [Visão geral e guias de operação](PROJECT_GUIDE.md)
- [Limites do exemplo público](PUBLICATION.md)
- [Preparação e substituição de dados](SANITIZATION.md)

Os destinos `example.test` e os endereços TEST-NET são ilustrativos. Configure autenticação, certificados e limites de rede antes de expor o hub. Senhas LDAP, comunidades SNMP, chaves SSH e segredos de sessão ficam na configuração local.

**Publicar código no GitHub não instala agentes nem atualiza servidores automaticamente.**

