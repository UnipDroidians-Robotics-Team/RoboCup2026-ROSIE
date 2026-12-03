#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import asyncio
import socket
import edge_tts


_old_getaddrinfo = socket.getaddrinfo

def force_ipv4(*args, **kwargs):
    return [
        x for x in _old_getaddrinfo(*args, **kwargs)
        if x[0] == socket.AF_INET
    ]

socket.getaddrinfo = force_ipv4


VOICE = "pt-BR-FranciscaNeural"
RATE  = "+0%"
PITCH = "+0Hz"


fala1 = (
    "Olá, pessoal! Eu sou a Rosie! "
    "Sim… igualzinha à robô dos Jetsons. "
    "E estou sendo construida e treinada para ter a mesma competência dela."
)

fala2 = (
    "Dani… quem vamos anunciar hoje? "
    "Minha best friend?"
)


async def salvar_mp3(texto, arquivo, tentativas=5):
    for i in range(1, tentativas + 1):
        try:
            print(f"[INFO] Gerando {arquivo} | tentativa {i}/{tentativas}")

            communicate = edge_tts.Communicate(
                texto,
                VOICE,
                rate=RATE,
                pitch=PITCH
            )

            await communicate.save(arquivo)

            print(f"[OK] Salvo: {arquivo}")
            return True

        except Exception as e:
            print(f"[ERRO] Falhou tentativa {i}: {e}")

            if i < tentativas:
                await asyncio.sleep(2)

    return False


async def main():
    ok1 = await salvar_mp3(fala1, "fala1.mp3")
    ok2 = await salvar_mp3(fala2, "fala2.mp3")

    if not ok1 or not ok2:
        print("\n[AVISO] Algum MP3 não foi gerado.")
        print("Provavelmente é bloqueio/rede/SSL no acesso ao Edge-TTS.")


if __name__ == "__main__":
    asyncio.run(main())
