"""Merge of a task's attachments: the ones of its model with the ones of an agent."""


def has_file(attachment):
    file = attachment.get("attachment")
    return isinstance(file, dict) and bool(file.get("uri"))


def merge_attachments(model_attachments, agent_attachments):
    """
    Follow the list of the model without ever losing a file of the agent.

    - Attachments are matched by name; a copy holding a file wins over an empty one.
    - A file whose attachment is no longer in the model is kept at the end of the list.
    - `order` is the position in the list: the mobile app 1.0.0 uses it as an index, and
      adds a duplicate when both differ.
    """
    remaining = [attachment for attachment in agent_attachments or [] if attachment]
    merged = []
    for model_attachment in model_attachments or []:
        name = model_attachment.get("name")
        copies = [a for a in remaining if a.get("name") == name]
        kept = next((a for a in copies if has_file(a)), copies[0] if copies else None)
        if kept is None:
            merged.append(model_attachment)
        else:
            merged.append(kept)
            remaining = [a for a in remaining if a is not kept]

    uris = {a["attachment"]["uri"] for a in merged if has_file(a)}
    for attachment in remaining:
        if has_file(attachment) and attachment["attachment"]["uri"] not in uris:
            uris.add(attachment["attachment"]["uri"])
            merged.append(attachment)

    return [{**attachment, "order": order} for order, attachment in enumerate(merged)]
