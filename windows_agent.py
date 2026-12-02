"""Windows metrics agent with optional signed administration from the hub."""
import os
if __name__ == "__main__":
    print('[API] Python iniciado. Carregando Waitress.', flush=True)
from waitress import serve
if __name__ == "__main__":
    print('[API] Carregando aplicacao.', flush=True)
from app import app

if __name__ == "__main__":
    from windows_services import start
    print('[API] Iniciando consulta de servicos em segundo plano.', flush=True)
    start()
    print('[API] Abrindo porta 8765 em ' + os.environ.get('MONITOR_BIND', '192.0.2.50'), flush=True)
    serve(app, host=os.environ.get("MONITOR_BIND", "192.0.2.50"), port=8765, threads=4)
