"""
Inicia o projeto inteiro com um único comando (ou o botão ▶ do VS Code):

  - o gateway (projeto.py)
  - o servidor web do painel (python -m http.server 8000)
  - abre o navegador em http://localhost:8000

Ctrl+C encerra tudo.
"""

import subprocess
import sys
import time
import webbrowser
from pathlib import Path

PASTA = Path(__file__).resolve().parent
PORTA = 8000


def main():
    processos = [
        subprocess.Popen([sys.executable, "projeto.py"], cwd=PASTA),
        subprocess.Popen(
            [sys.executable, "-m", "http.server", str(PORTA)],
            cwd=PASTA,
            stderr=subprocess.DEVNULL,  # esconde o log de cada requisição
        ),
    ]
    print(f"Painel em http://localhost:{PORTA}  (Ctrl+C para encerrar)", flush=True)
    time.sleep(2)
    webbrowser.open(f"http://localhost:{PORTA}")

    try:
        while all(p.poll() is None for p in processos):
            time.sleep(0.5)
        print("Um dos processos terminou; encerrando o restante.")
    except KeyboardInterrupt:
        print("\nEncerrando...")
    finally:
        for p in processos:
            if p.poll() is None:
                p.terminate()
        for p in processos:
            p.wait(timeout=5)


if __name__ == "__main__":
    main()
