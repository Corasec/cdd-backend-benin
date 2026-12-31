from no_sql_client import NoSQLClient


def move(obj, siblings, step):
    """Move a phase, an activity or a task one place up (-1) or down (+1).

    `siblings` holds the elements ordered together, `obj` included: the phases, the
    activities of one phase, or the tasks of one activity.
    """
    elements = list(siblings.order_by("order", "id"))
    position = next(i for i, element in enumerate(elements) if element.pk == obj.pk)
    target = position + step
    if not 0 <= target < len(elements):
        return
    orders = [element.order for element in elements]
    if len(set(orders)) < len(orders):
        orders = range(1, len(elements) + 1)
    elements[position], elements[target] = elements[target], elements[position]

    nsc = NoSQLClient()
    design = nsc.get_db("process_design")
    for element, order in zip(elements, orders):
        if element.order != order:
            element.order = order
            element.save()
            nsc.update_doc(design, element.couch_id, {"order": order})
