"""Source-bound corrections for complete, unambiguous theoretical commands.

No ROS, map lookup, fixed person names or object catalog. A rule must consume the
WHOLE command; otherwise Qwen's proposal is left to the normal validator. This is
not a general semantic validator and must not be used as a physical executor.
"""
import re


def command_plan(text):
    """Return a reference plan for a supported grammar, or None (no correction)."""
    text = re.sub(r'\s+', ' ', text.strip().rstrip('.!?'))
    text = re.sub(r'^please ', '', text, flags=re.I)
    text = re.sub(r',(?=\s+then\b)', '', text, flags=re.I)
    # Do not accidentally consume additional goals/conditions inside a slot.
    def match(pattern):
        result = re.fullmatch(pattern, text, re.I)
        if result is None:
            return None
        slots = result.groupdict()
        for key, value in slots.items():
            if not value or len(value) > 80 or re.search(
                    r'[\n\r<>\[\]{};.!?]|\b(?:and|then|before|after|unless|if|not|never|except|or|until|while|without)\b', value, re.I):
                return None
            if value.casefold() in {'it', 'them', 'him', 'her', 'there', 'here', 'someone'}:
                return None
            slots[key] = re.sub(r'\boficce\b', 'office', value, flags=re.I)
        return slots

    def step(operation, target, **extra):
        return dict(operation=operation, target=target, **extra)

    def plan(category, *steps):
        return dict(status='proposed', category=category, steps=list(steps))

    slots = match(r'(?:Navigate|Navigates|Go) to (?:the )?(?P<source>.+?) then (?:locate|locates|find|look for) (?P<person>.+?) and follow (?:them|him|her) to (?:the )?(?P<destination>.+)')
    if slots:
        return plan('person_interaction', step('navigate', slots['source']),
                    step('find_person', slots['person']),
                    step('follow_person_to', slots['person'], destination=slots['destination']))

    slots = match(r'(?:Navigate|Go) to (?:the )?(?P<source>.+?) then (?:locate|find|look for) (?:a|an|the) (?P<object>.+?) and (?:take|pick up|grasp) it\.? and (?:bring|deliver) it to me')
    if slots:
        return plan('object_handling', step('navigate', slots['source']),
                    step('find_object', slots['object']), step('pick', slots['object']),
                    step('navigate', "the operator's starting position"),
                    step('find_person', 'the operator'), step('handover', 'the operator'))

    slots = match(r'Tell me how many (?P<subject>people|persons|guests) (?:in|at) (?:the )?(?P<location>.+?) are wearing (?P<clothing>.+)')
    if slots:
        subject = slots['subject'] + ' wearing ' + slots['clothing']
        if len(subject) > 80:
            return None
        return plan('counting', step('navigate', slots['location']),
                    step('find_person', subject), step('count_people', subject),
                    step('report', 'the operator'))

    slots = match(r'Tell me how many (?P<subject>.+?) (?:there are|are) (?:on|in|at) (?:the )?(?P<location>.+)')
    if slots:
        subject, location = slots['subject'], slots['location']
        people = bool(re.search(r'\b(?:people|persons?|guests?)\b', subject, re.I))
        return plan('counting', step('navigate', location),
                    step('find_person' if people else 'find_object', subject),
                    step('count_people' if people else 'count_objects', subject),
                    step('report', 'the operator'))

    slots = match(r'(?:Tell me )?what is the (?P<comparison>heaviest|lightest|largest|smallest|thinnest|thickest) object (?P<preposition>on|in|at) (?:the )?(?P<location>.+)')
    if slots:
        objects = 'objects ' + slots['preposition'].lower() + ' ' + slots['location']
        if len(objects) > 80:
            return None
        return plan('object_handling', step('navigate', slots['location']),
                    step('find_object', objects),
                    step('estimate_' + slots['comparison'].lower(), objects),
                    step('report', 'the operator'))

    slots = match(r'Follow (?P<person>.+?) (?:in|at) (?:the )?(?P<location>.+)')
    if slots:
        return plan('person_interaction', step('navigate', slots['location']),
                    step('find_person', slots['person']), step('follow_person', slots['person']))

    slots = match(r'Follow (?P<person>.+?) from (?:the )?(?P<source>.+?) to (?:the )?(?P<destination>.+)')
    if slots:
        return plan('person_interaction', step('navigate', slots['source']),
                    step('find_person', slots['person']),
                    step('follow_person_to', slots['person'], destination=slots['destination']))

    slots = match(r'(?:Meet|Find|Locate|Look for) (?P<person>.+?) (?:in|at) (?:the )?(?P<location>.+?) and follow (?:them|him|her)')
    if slots:
        return plan('person_interaction', step('navigate', slots['location']),
                    step('find_person', slots['person']), step('follow_person', slots['person']))

    slots = match(r'(?:Salute|Greet|Say hello to) (?P<person>.+?) (?:in|at) (?:the )?(?P<location>.+?) and follow (?:them|him|her)')
    if slots:
        person = slots['person']
        return plan('person_interaction', step('navigate', slots['location']),
                    step('find_person', person), step('greet', person), step('follow_person', person))

    slots = match(r'(?:Salute|Greet|Say hello to) (?P<person>.+?) (?:in|at) (?:the )?(?P<source>.+?) and (?:escort|guide|take) (?:them|him|her) to (?:the )?(?P<destination>.+)')
    if slots:
        person = slots['person']
        return plan('person_interaction', step('navigate', slots['source']),
                    step('find_person', person), step('greet', person),
                    step('guide_person', person, destination=slots['destination']))

    slots = match(r'(?:Say|Tell) your team[\u2019\x27]?s affiliation to (?P<person>.+?) (?:in|at) (?:the )?(?P<location>.+)')
    if slots:
        return plan('person_interaction', step('navigate', slots['location']),
                    step('find_person', slots['person']),
                    step('tell', slots['person'], information="my team's affiliation"))

    slots = match(r'Introduce yourself to (?P<person>.+?) (?:in|at) (?:the )?(?P<location>.+?) and answer a question')
    if slots:
        person = slots['person']
        return plan('person_interaction', step('navigate', slots['location']),
                    step('find_person', person), step('introduce_self', person),
                    step('listen_question', person), step('answer_question', person))

    slots = match(r'Introduce yourself to (?P<person>.+?) (?:in|at) (?:the )?(?P<source>.+?) and (?:take|guide|escort) (?:them|him|her) to (?:the )?(?P<destination>.+)')
    if slots:
        person = slots['person']
        return plan('person_interaction', step('navigate', slots['source']),
                    step('find_person', person), step('introduce_self', person),
                    step('guide_person', person, destination=slots['destination']))

    slots = match(r'(?:Take|Guide|Escort) (?P<person>.+?) from (?:the )?(?P<source>.+?) to (?:the )?(?P<destination>.+)')
    if slots:
        # "Take the cup ..." must never turn into guiding a person. For this
        # grammar a person is an explicit person phrase or a capitalized name.
        person = slots['person']
        if re.search(r'\b(?:person|guest)\b', person, re.I) or re.fullmatch(r'[A-ZÀ-Ý][\w-]*(?: [A-ZÀ-Ý][\w-]*)*', person):
            return plan('person_interaction', step('navigate', slots['source']),
                        step('find_person', person),
                        step('guide_person', person, destination=slots['destination']))

    slots = match(r'(?:Navigate|Go) to (?:the )?(?P<source>.+?) then (?:locate|find|look for) (?:a|an|the) (?P<object>.+?) and (?:take|pick up|grasp) it and (?:bring|deliver|give) it to (?:the )?(?P<person>.+?) (?:in|at) (?:the )?(?P<destination>.+)')
    if slots is None:
        slots = match(r'(?:Find|Locate|Look for) (?:a|an|the) (?P<object>.+?) (?:in|at|on) (?:the )?(?P<source>.+?) then (?:take|pick up|grasp) it and (?:bring|deliver|give) it to (?:the )?(?P<person>.+?) (?:in|at) (?:the )?(?P<destination>.+)')
    if slots:
        # Accept a named recipient or explicit person selection. Do not reinterpret
        # delivery to a surface as a handover, or an unresolved pronoun as a name.
        if not (re.search(r'\b(?:person|guest)\b', slots['person'], re.I)
                or re.fullmatch(r'[A-ZÀ-Ý][\w-]*(?: [A-ZÀ-Ý][\w-]*)*', slots['person'])):
            return None
        return plan('object_handling', step('navigate', slots['source']),
                    step('find_object', slots['object']), step('pick', slots['object']),
                    step('navigate', slots['destination']), step('find_person', slots['person']),
                    step('handover', slots['person']))

    slots = match(r'(?:Bring|Fetch|Get) me (?:a |an |the )?(?P<object>.+?) from (?:the )?(?P<source>.+)')
    if slots:
        return plan('object_handling', step('navigate', slots['source']),
                    step('find_object', slots['object']), step('pick', slots['object']),
                    step('navigate', "the operator's starting position"),
                    step('find_person', 'the operator'), step('handover', 'the operator'))
    return None
