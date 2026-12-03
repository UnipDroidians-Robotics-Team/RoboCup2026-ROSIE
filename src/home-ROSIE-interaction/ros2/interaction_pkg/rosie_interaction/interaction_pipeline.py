from .interaction_core import processar_mensagem

from .interaction_dispatcher import executar_guide

from .interaction_nlu import interpret_text


def processar_interacao(mensagem, navigation_requester=None, vision_requester=None, manipulation_requester=None, task_controller=None, on_guide=None):

    guide = processar_mensagem(mensagem)

    if guide is None:
        return None

    if on_guide is not None:
        on_guide(guide)

    return executar_guide(guide, navigation_requester, vision_requester, manipulation_requester, task_controller)

def processar_texto(texto, navigation_requester=None, vision_requester=None, manipulation_requester=None, task_controller=None, on_guide=None):

    mensagem = interpret_text(texto)

    if mensagem is None:
        return None

    return processar_interacao(mensagem, navigation_requester, vision_requester, manipulation_requester, task_controller, on_guide)
