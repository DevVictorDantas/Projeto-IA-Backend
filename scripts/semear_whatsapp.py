"""Semeia (pela API no ar, em modo simulador) o banco descartável empresta_ai_manual para testar os avisos e o menu do WhatsApp no simulador."""
import os
import sys

import httpx
from dotenv import load_dotenv

load_dotenv()

API = "http://localhost:8000"
SENHA = "senha-forte-10"
c = httpx.Client(base_url=API, timeout=20)


def ok(r):
    if r.status_code >= 400:
        print("ERRO", r.request.method, r.request.url, r.status_code, r.text)
        sys.exit(1)
    return r.json() if r.content else None


def entrar(login, senha=SENHA):
    d = ok(c.post("/auth/entrar", json={"login": login, "senha": senha}))
    return {"Authorization": f"Bearer {d['access_token']}"}, d["conta"]


adm, _ = entrar(os.environ["ADMIN_USERNAME"], os.environ["ADMIN_SENHA"])
com = ok(c.post("/comunidades", json={"nome": "Condomínio Jardim"}, headers=adm))
cid = com["id"]
for email, user, papel in [("victor@teste.com", "victor", "Administrador"), ("ana@teste.com", "ana", "Membro")]:
    ok(c.post("/contas", json={"email": email, "username": user, "senha": SENHA, "comunidade_id": cid, "papel": papel}, headers=adm))

hv, _ = entrar("victor")
ha, _ = entrar("ana")
ok(c.patch("/auth/eu", json={"telefone": "(11) 98888-1111", "avisos_whatsapp": True}, headers=hv))
ok(c.patch("/auth/eu", json={"telefone": "(11) 97777-2222", "avisos_whatsapp": True}, headers=ha))
hv["X-Comunidade"] = cid
ha["X-Comunidade"] = cid

obj = {}
for nome, cat in [("Furadeira Bosch", "Ferramentas"), ("O Hobbit", "Livro"), ("Catan", "Jogo de tabuleiro"), ("Zelda BOTW", "Video game")]:
    obj[nome] = ok(c.post("/objetos", json={"nome": nome, "categoria": cat, "estado_conservacao": "Bom"}, headers=hv))["id"]
for nome, cat in [("Escada de alumínio", "Ferramentas"), ("Duna", "Livro")]:
    obj[nome] = ok(c.post("/objetos", json={"nome": nome, "categoria": cat, "estado_conservacao": "Ótimo"}, headers=ha))["id"]

ct_ana = ok(c.post("/contatos", json={"nome": "Ana Souza", "telefone": "(11) 97777-2222", "email": "", "observacao": ""}, headers=hv))["id"]
ct_raf = ok(c.post("/contatos", json={"nome": "Rafael Gomes", "telefone": "(11) 96666-3333", "email": "", "observacao": "", "avisar_whatsapp": True}, headers=hv))["id"]
codigo = ok(c.post(f"/contatos/{ct_ana}/convite", headers=hv))["codigo"]
ha_sem = {k: v for k, v in ha.items() if k != "X-Comunidade"}
ok(c.post("/convites/usar", json={"codigo": codigo}, headers=ha_sem))

ok(c.post("/emprestimos", json={"objeto_id": obj["Furadeira Bosch"], "contato_id": ct_ana, "data_emprestimo": "", "prazo_dias": 10, "observacao": ""}, headers=hv))
ok(c.post("/emprestimos", json={"objeto_id": obj["O Hobbit"], "contato_id": ct_raf, "data_emprestimo": "", "prazo_dias": 7, "observacao": ""}, headers=hv))
print("ok: comunidade", cid)
