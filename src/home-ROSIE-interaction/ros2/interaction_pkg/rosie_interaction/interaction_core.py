
def processar_mensagem(mensagem):

    if not isinstance(mensagem, dict):

        print("Não consegui interpretar a mensagem.")
        print("Pode repetir, por favor?")
        return

    if "intent" not in mensagem:

        print("Não consegui identificar o que você quer fazer.")
        print("Pode repetir, por favor?")
        return

    if "data" not in mensagem:

        print("Entendi o pedido, mas faltam informações.")
        print("Pode repetir com mais detalhes?")
        return

    intent = mensagem["intent"]

    if mensagem["intent"] == "question":

        return processar_question(mensagem)

    elif mensagem["intent"] == "navigate":

        return processar_navigate(mensagem)

    elif intent == "greeting":

        kind = mensagem.get("data", {}).get("kind")
        if kind in ("morning", "afternoon", "evening", "wellbeing", "casual"):
            return {"intent": "greeting", "kind": kind}
        return {"intent": "greeting"}

    elif mensagem["intent"] == "identity_quest":

        return processar_identity_quest(mensagem)

    elif intent in ("follow_person", "register_person"):

        return process_person(mensagem)

    elif intent == "perceive_scene":
        return process_scene(mensagem)

    elif intent == "manipulate_object":
        return process_manipulation(mensagem)

    elif intent == "control_task":
        return process_control_task(mensagem)

    else:
        print("Entendi o pedido, mas ainda não consigo realizar essa ação.")

def processar_navigate(mensagem):

    intent = mensagem["intent"]

    if isinstance(mensagem["data"], dict):

        if mensagem["data"]:

            if "target" in mensagem["data"]:

                target = mensagem["data"]["target"]

                if isinstance(target, str):

                    target_limpo = target.strip()

                    if target_limpo:
                        print("Intent received:", intent)
                        print("Destination:", target_limpo)

                        guide = {
                            "intent": intent,
                            "target": target_limpo
                        }

                        return guide
                    else:
                        print("Não entendi o destino.")
                        print("Pode repetir para onde devo ir?")

                else:
                    print("Não consegui entender a informação.")
                    print("Pode repetir, por favor?")

            else:
                print("Não entendi o destino.")
                print("Para onde você quer que eu vá?")

        else:
            print("Não entendi o destino.")
            print("Para onde você quer que eu vá?")

    else:
        print("Não consegui entender a instrução.")
        print("Pode repetir, por favor?")

def processar_question(mensagem):

    intent = mensagem["intent"]

    if isinstance(mensagem["data"], dict):

        if mensagem["data"]:

            if "text" in mensagem["data"]:

                text = mensagem["data"]["text"]

                if isinstance(text, str):

                    text_limpo = text.strip()

                    if text_limpo:
                        print("Intent received:", intent)
                        print("Question:", text_limpo)

                        guide = {
                            "intent": intent,
                            "text": text_limpo
                        }

                        return guide

                    else:
                        print("Não entendi a pergunta.")
                        print("Pode repetir, por favor?")

                else:
                    print("Não consegui entender a informação.")
                    print("Pode repetir, por favor?")

            else:
                print("Não entendi a pergunta.")
                print("Por favor, informe-a.")

        else:
            print("Não entendi a pergunta.")
            print("Pode repetir, por favor?")

    else:
        print("Não consegui entender a instrução.")
        print("Pode repetir, por favor?")

def processar_identity_quest(mensagem):

    data = mensagem.get("data")

    if not isinstance(data, dict):
        return None

    field = data.get("field")

    if not isinstance(field, str) or not field.strip():
        return None

    return {"intent": "identity_quest", "field": field}

def process_person(message):

    data = message.get("data")

    intent = message.get("intent")

    if not isinstance(data, dict):
        return None

    name = data.get("name", "")

    if not isinstance(name, str):
        return None

    name = name.strip()

    if intent == "register_person" and not name:
        return None

    return {"intent": intent, "name": name}

def process_scene(message):

    intent = message.get("intent")

    data = message.get("data")

    if not isinstance(data, dict):
            return None

    query = data.get("query")

    operation = data.get("operation")

    allowed_operations = ("find_object", "count_people", "count_objects")

    if not operation in allowed_operations:
        return None

    if operation == "count_people":
        return {"intent": intent, "operation": operation}

    if not isinstance(query, str) or not query.strip():
        return None

    query = query.strip()

    return {"intent": intent, "operation": operation, "query": query}

def process_manipulation(message):

    data = message.get("data")

    if not isinstance(data, dict):
        return None

    operation = data.get("operation")

    allowed_operations = (
        "pick",
        "place",
        "pick_and_place",
        "pick_and_place_many"
    )

    if operation not in allowed_operations:
        return None

    object_name = data.get("object_name", "")

    if not isinstance(object_name, str):
        return None

    object_name = object_name.strip()

    if operation in ("pick", "pick_and_place") and not object_name:
        return None

    result = {
        "intent": "manipulate_object",
        "operation": operation,
        "object_name": object_name
    }

    if operation != "pick":

        target = data.get("target", "")

        if not isinstance(target, str):
            return None

        target = target.strip()

        allowed_targets = {
            "place": ("", "table", "person"),
            "pick_and_place": ("", "table", "person", "same"),
            "pick_and_place_many": ("", "table", "person", "shelf")
        }

        if target not in allowed_targets[operation]:
            return None

        result["target"] = target or "table"

    if operation == "pick_and_place_many":
        count = data.get("count", 0)

        if isinstance(count, bool) or not isinstance(count, int):
            return None

        if count < 0:
            return None

        result["count"] = count

    return result

def process_control_task(message):

    data = message.get("data")

    if not isinstance(data, dict):
        return None

    operation = data.get("operation")

    allowed_operations = (
        "cancel_current",
        "stop_following"
    )

    if operation not in allowed_operations:
        return None

    return {
        "intent": "control_task",
        "operation": operation
    }

if __name__ == "__main__":

    nav = {
        "intent": "navigate",
        "data": {
            "target": "Banheiro"
        }
    }

    qst = {
        "intent": "question",
        "data": {
            "text": "Onde fica a Disneylandia?"
        }
    }

    chs = {
        "intent": "choose",
        "data": {
            "text": "Escolha uma cor"
        }
    }

    inc = {
        "intent": "navigate",
        "data": {

        }
    }

    err = {
        "intent": "navigate",
        "data": {
            "text": "Vai pra lá"
        }
    }

    tvz = {
        "intent": "navigate",
        "data": {
            "target": ""
        }
    }

    tbk = {
        "intent": "navigate",
        "data": {
            "target": "   "
        }
    }

    tsb = {
        "intent": "navigate",
        "data": {
            "target": "   Quarto das crianças   "
        }
    }

    tnb = {
        "intent": "navigate",
        "data": {
            "target": 123
        }
    }

    nmb = {
        "intent": "navigate",
        "data": 123
    }

    inv = "Vá para cozinha"

    sem_intent = {
        "data": {
            "target": "Cozinha"
        }
    }

    sem_data = {
        "intent": "navigate"
    }

    mensagens_testes = [nav, qst, chs, inc, err, tvz, tbk, tsb, tnb, nmb, inv, sem_intent, sem_data]

    for mensagem in mensagens_testes:

        print()

        resultado = processar_mensagem(mensagem)

        if resultado is not None:
            print()
            print("Resultado:", resultado)
        print()
        print("-" * 30)
