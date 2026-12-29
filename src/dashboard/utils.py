from datetime import datetime
from operator import itemgetter
import re

from django.template.defaultfilters import date as _date
from django.contrib.auth.hashers import make_password
from authentication.models import Facilitator
from no_sql_client import NoSQLClient
from process_manager.attachments import merge_attachments
from process_manager.models import Task, Phase, Activity, Project
from cloudant.document import Document

from administrativelevels import models as administrativelevels_models
import unicodedata
from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE, AGENT_ROLE, ADM_LIST
from collections import Counter, defaultdict, OrderedDict
from datetime import datetime


def structure_the_words(word):
    return (" ").join(re.findall(r"[A-Z][^A-Z]*|[^A-Z]+", word)).lower().capitalize()


def strip_accents(s):
    return "".join(
        c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn"
    )


def sort_dictionary_list_by_field(list_to_be_sorted, field, reverse=False):
    return sorted(list_to_be_sorted, key=itemgetter(field), reverse=reverse)


def get_month_range(start, end=datetime.now(), fmt="Y F"):
    start = start.month + 12 * start.year
    end = end.month + 12 * end.year
    months = list()
    for month in range(start - 1, end):
        y, m = divmod(month, 12)
        months.insert(0, (f"{y}-{m+1}", _date(datetime(y, m + 1, 1), fmt)))
    return months


def unix_time_millis(dt):
    epoch = datetime.utcfromtimestamp(0)
    return int((dt - epoch).total_seconds() * 1000)


def clean_not_same_leveladministrative_levels(query_result):
    level_counts = Counter(item["administrative_level"] for item in query_result)
    most_common_level = level_counts.most_common(1)[0][0]
    query_result = [
        item
        for item in query_result
        if item["administrative_level"] == most_common_level
    ]
    return query_result


def get_choices(query_result, id_key="id", text_key="name", empty_choice=True):
    # choices = list({(i[id_key], i[text_key]) for i in query_result})
    choices = []
    [choices.append((i[id_key], i[text_key])) for i in query_result if i not in choices]
    if empty_choice:
        choices = [("", "")] + choices
    return choices


def get_administrative_levels_by_level(administrative_levels_db, level=None):
    filters = {"type": "administrative_level"}
    if level:
        filters["administrative_level"] = level
    else:
        filters["parent_id"] = None
    parent_id = administrative_levels_db.get_query_result(filters)[:][0][
        "administrative_id"
    ]
    data = administrative_levels_db.get_query_result(
        {
            "type": "administrative_level",
            "parent_id": parent_id,
        }
    )
    # data = clean_not_same_leveladministrative_levels(data)
    data = [doc for doc in data]
    return data


def get_administrative_levels_by_level_and_name(
    administrative_levels_db, level, name, empty_choice=True, attrs={}
):
    filters = {
        "type": "administrative_level",
        "administrative_level": level,
        "name": name,
    }
    for attr, value in attrs.items():
        filters[attr] = value
    query_result = administrative_levels_db.get_query_result(filters)
    return query_result


def get_administrative_levels_by_type(
    administrative_levels_db, level, empty_choice=True, attrs={}
):
    filters = {"type": "administrative_level", "administrative_level": level}
    for attr, value in attrs.items():
        filters[attr] = value
    query_result = administrative_levels_db.get_query_result(filters)
    return query_result


def get_administrative_levels_by_sql_id(
    administrative_levels_db, sql_id, empty_choice=True, attrs={}
):
    filters = {"type": "administrative_level", "administrative_id": sql_id}
    for attr, value in attrs.items():
        filters[attr] = value
    query_result = administrative_levels_db.get_query_result(filters)
    return query_result


def get_all_docs_administrative_levels_by_type(administrative_levels, level):
    result = []
    for doc in administrative_levels:
        doc = doc.get("doc")
        if (
            doc.get("type") == "administrative_level"
            and doc.get("administrative_level") == level
        ):
            result.append(doc)
    return result


def get_all_docs_administrative_levels_by_type_and_parent_id(
    administrative_levels, level, parent_id
):
    result = []
    for doc in administrative_levels:
        doc = doc.get("doc")
        if (
            doc.get("type") == "administrative_level"
            and doc.get("administrative_level") == level
            and doc.get("parent_id") == parent_id
        ):
            result.append(doc)
    return result


def get_all_docs_administrative_levels_by_type_and_administrative_id(
    administrative_levels, level, administrative_id
):
    result = []
    for doc in administrative_levels:
        doc = doc.get("doc")
        if (
            doc.get("type") == "administrative_level"
            and doc.get("administrative_level") == level
            and doc.get("administrative_id") == administrative_id
        ):
            result.append(doc)
    return result


def get_all_docs_administrative_levels_by_type_and_parent_id_include_parent(
    administrative_levels, level, parent_level, parent_id
):
    result = []
    for doc in administrative_levels:
        doc = doc.get("doc")
        if (
            doc.get("type") == "administrative_level"
            and doc.get("administrative_level") == level
            and doc.get("parent_id") == parent_id
        ) or (
            doc.get("type") == "administrative_level"
            and doc.get("administrative_level") == parent_level
            and doc.get("administrative_id") == parent_id
        ):
            result.append(doc)
    return result


def get_administrative_level_choices(administrative_levels_db, empty_choice=True):
    country_id = administrative_levels_db.get_query_result(
        {
            "type": "administrative_level",
            "parent_id": None,
        }
    )[:][0]["administrative_id"]
    query_result = administrative_levels_db.get_query_result(
        {
            "type": "administrative_level",
            "parent_id": country_id,
        }
    )
    # fix to make sure administrative levels in query_result
    # are on the same level. Maybe irrelevant depending on the dataset
    query_result = clean_not_same_leveladministrative_levels(query_result)

    return get_choices(query_result, "administrative_id", "name", empty_choice)


def get_child_administrative_levels(administrative_levels_db, parent_id):
    data = administrative_levels_db.get_query_result(
        {
            "type": "administrative_level",
            "parent_id": parent_id,
        }
    )
    data = [doc for doc in data]
    return data


def get_parent_administrative_level(administrative_levels_db, administrative_id):
    parent = None
    docs = administrative_levels_db.get_query_result(
        {"administrative_id": administrative_id, "type": "administrative_level"}
    )

    try:
        doc = administrative_levels_db[docs[0][0]["_id"]]
        if "parent_id" in doc and doc["parent_id"]:
            administrative_id = doc["parent_id"]
            docs = administrative_levels_db.get_query_result(
                {"administrative_id": administrative_id, "type": "administrative_level"}
            )
            parent = administrative_levels_db[docs[0][0]["_id"]]
    except Exception:
        pass
    return parent


def get_region_of_village_by_sql_id(administrative_levels_db, village_sql_id):
    canton = get_parent_administrative_level(administrative_levels_db, village_sql_id)
    if canton:
        commune = get_parent_administrative_level(
            administrative_levels_db, canton["administrative_id"]
        )
        if commune:
            prefecture = get_parent_administrative_level(
                administrative_levels_db, commune["administrative_id"]
            )
            if prefecture:
                return get_parent_administrative_level(
                    administrative_levels_db, prefecture["administrative_id"]
                )

    return None


def get_departement_of_administrative_level_by_sql_id(administrative_levels_db, sql_id):
    departement = parent = None
    adm_lvl = get_administrative_levels_by_sql_id(administrative_levels_db, sql_id)[:][
        0
    ]
    if adm_lvl["administrative_level"] == ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT:
        departement = adm_lvl
    else:
        parent = get_parent_administrative_level(
            administrative_levels_db, adm_lvl["administrative_id"]
        )
        # keep fetching parent until it's a "département",
        # using range to avoid potential infinite loop
        for i in range(1, len(ADMINISTRATIVE_LEVEL_TYPE)):
            if parent["administrative_level"] == ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT:
                departement = parent
                break
            parent = get_parent_administrative_level(
                administrative_levels_db, parent["administrative_id"]
            )
    return departement


def get_documents_by_type(db, _type, empty_choice=True, attrs={}):
    filters = {"type": _type}
    for attr, value in attrs.items():
        filters[attr] = value
    query_result = db.get_query_result(filters)
    return query_result


# # TODO Refactor para la nueva logica
# def create_task_all_facilitators(database, task_model, develop_mode=False, trainning_mode=False):
#     facilitators = Facilitator.objects.filter(develop_mode=develop_mode, training_mode=trainning_mode)
#     nsc = NoSQLClient()
#     nsc_database = nsc.get_db(database)
#     task = nsc_database.get_query_result({"_id": task_model.couch_id})[0]
#     activity = nsc_database.get_query_result({"_id": task_model.activity.couch_id})[0]
#     phase = nsc_database.get_query_result({"_id": task_model.phase.couch_id})[0]
#     project = nsc_database.get_query_result({"_id": task_model.project.couch_id})[0]
#     for facilitator in facilitators:
#         facilitator_database = nsc.get_db(facilitator.no_sql_db_name)
#         print(facilitator.no_sql_db_name, facilitator.username)
#         facilitator_administrative_levels = facilitator_database.get_query_result(
#             {"type": "facilitator"}
#         )[0]
#         fc_project = facilitator_database.get_query_result(
#             {"type": "project", "name": project[0]['name']}
#         )[0]

#         # check if the project exists
#         if not fc_project:
#             # create the project on the facilitator database
#             nsc.create_document(facilitator_database, project[0])

#         # Iterate every administrative level assigned to the facilitator
#         for administrative_level in facilitator_administrative_levels[0]['administrative_levels']:

#             # Get phase
#             new_phase = phase[0].copy()
#             del new_phase['_id']
#             del new_phase['_rev']
#             new_phase['administrative_level_id'] = administrative_level['id']
#             new_phase['project_id'] = project[0]['_id']
#             fc_phase = facilitator_database.get_query_result(new_phase)[0]
#             # Check if the phase was found
#             if len(fc_phase) < 1:
#                 # create the phase
#                 nsc.create_document(facilitator_database, new_phase)
#                 # Get phase
#                 fc_phase = facilitator_database.get_query_result(new_phase)[0]
#             # Get or create  activity
#             new_activity = activity[0].copy()
#             del new_activity['_id']
#             del new_activity['_rev']
#             new_activity['administrative_level_id'] = administrative_level['id']
#             new_activity['project_id'] = project[0]['_id']
#             new_activity['phase_id'] = fc_phase[0]['_id']

#             fc_activity = facilitator_database.get_query_result(new_activity)[0]

#             # Check if the activity was found
#             if len(fc_activity) < 1:
#                 # create the activity
#                 nsc.create_document(facilitator_database, new_activity)
#                 # Get activity
#                 fc_activity = facilitator_database.get_query_result(new_activity)[0]

#             # Get or create  task
#             new_task = task[0].copy()
#             del new_task['_id']
#             del new_task['_rev']
#             new_task['administrative_level_id'] = administrative_level['id']
#             new_task['administrative_level_name'] = administrative_level['name']
#             new_task['project_id'] = project[0]['_id']
#             new_task['phase_id'] = fc_phase[0]['_id']
#             new_task['activity_id'] = fc_activity[0]['_id']

#             fc_task = facilitator_database.get_query_result(new_task)[0]

#             # Check if the task was found
#             if len(fc_task) < 1:
#                 # create the activity
#                 nsc.create_document(facilitator_database, new_task)
#                 # Get activity
#                 fc_task = facilitator_database.get_query_result(new_task)[0]
#             print(fc_task)
#             print(administrative_level)


# TODO Refactor para la nueva logica
def create_task_all_facilitators(
    database,
    task_model,
    develop_mode=False,
    trainning_mode=False,
    no_sql_db=False,
    fc_list=[],
    adm_list=[],
):
    # get only facilitators suitables for the task
    f_managers = Facilitator.objects.filter(role=task_model.manager_role)
    # if provided finite list of FC, filter
    if fc_list:
        f_managers = f_managers.filter(username__in=fc_list)
    # f_managers = Facilitator.objects.filter(role=task_model.manager_role).exclude(username__contains="FC_")
    if no_sql_db:
        facilitators = f_managers.filter(
            develop_mode=develop_mode,
            training_mode=trainning_mode,
            no_sql_db_name=no_sql_db,
        )
    else:
        facilitators = f_managers.filter(
            develop_mode=develop_mode, training_mode=trainning_mode
        )

    nsc = NoSQLClient()
    nsc_database = nsc.get_db(database)
    task = nsc_database.get_query_result({"_id": task_model.couch_id})[0]
    activity = nsc_database.get_query_result({"_id": task_model.activity.couch_id})[0]
    phase = nsc_database.get_query_result({"_id": task_model.phase.couch_id})[0]
    project = nsc_database.get_query_result({"_id": task_model.project.couch_id})[0]
    for facilitator in facilitators:
        facilitator_database = nsc.get_db(facilitator.no_sql_db_name)
        print(facilitator.no_sql_db_name, facilitator.username)
        facilitator_administrative_levels = facilitator_database.get_query_result(
            {"type": "facilitator"}
        )[0]
        fc_project = facilitator_database.get_query_result(
            {"type": "project", "name": project[0]["name"]}
        )[0]

        # check if the project exists
        if not fc_project:
            # create the project on the facilitator database
            nsc.create_document(facilitator_database, project[0])

        # Iterate every administrative level assigned to the facilitator
        for administrative_level in facilitator_administrative_levels[0][
            "administrative_levels"
        ]:
            # if a list of administrative level is specify
            if adm_list and administrative_level["name"] not in adm_list:
                continue

            adm_database = nsc.get_db("administrative_levels")
            adm_lvl = adm_database.get_query_result(
                {"administrative_id": administrative_level["id"]}
            )[0][0]
            # print("res: ", adm_lvl)
            is_acsdcc = (facilitator.role == AGENT_ROLE.ACSDCC) and (
                adm_lvl["administrative_level"] == ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT
            )
            is_fgb = (facilitator.role == AGENT_ROLE.FGB) and (
                adm_lvl["administrative_level"] == ADMINISTRATIVE_LEVEL_TYPE.COMMUNE
            )
            is_sc = (facilitator.role == AGENT_ROLE.SC) and (
                adm_lvl["administrative_level"]
                == ADMINISTRATIVE_LEVEL_TYPE.ARRONDISSEMENT
            )
            is_ft = (facilitator.role == AGENT_ROLE.FT) and (
                adm_lvl["administrative_level"]
                == ADMINISTRATIVE_LEVEL_TYPE.ARRONDISSEMENT
            )
            is_fc = (facilitator.role == AGENT_ROLE.FC) and (
                adm_lvl["administrative_level"] == ADMINISTRATIVE_LEVEL_TYPE.VILLAGE
            )
            is_valid_for_task = is_acsdcc or is_fgb or is_sc or is_ft or is_fc

            if not is_valid_for_task:
                print(f"Invalid task for {administrative_level['name']}")
                continue

            # Get phase
            print("-------getting phase")
            new_phase = phase[0].copy()
            del new_phase["_id"]
            del new_phase["_rev"]
            new_phase["administrative_level_id"] = administrative_level["id"]
            new_phase["project_id"] = project[0]["_id"]
            new_phase["sql_id"] = task_model.phase.id  # Add sql_id
            # fc_phase = facilitator_database.get_query_result(new_phase)[0]

            # Search phase by id
            fc_phase = facilitator_database.get_query_result(
                {
                    "administrative_level_id": administrative_level["id"],
                    "project_id": project[0]["_id"],
                    "type": new_phase["type"],
                    "sql_id": task_model.phase.id,
                }
            )[0]
            if len(fc_phase) < 1:  # if no phase find by "Search phase by id"
                # Search phase by order
                fc_phase = facilitator_database.get_query_result(
                    {
                        "administrative_level_id": administrative_level["id"],
                        "project_id": project[0]["_id"],
                        "type": new_phase["type"],
                        "order": new_phase["order"],
                    }
                )[0]

            # if the phase wasn't found
            if len(fc_phase) < 1:
                # create the phase
                nsc.create_document(facilitator_database, new_phase)
                print("------phase created")
                # Get phase
                fc_phase = facilitator_database.get_query_result(new_phase)[0]
            else:
                # Update phase if it exists
                _fc_phase = fc_phase[0].copy()
                _fc_phase["name"] = task_model.phase.name
                _fc_phase["description"] = task_model.phase.description
                _fc_phase["order"] = task_model.phase.order
                _fc_phase["sql_id"] = task_model.phase.id  # update doc by adding sql_id

                if _fc_phase != fc_phase[0]:
                    nsc.update_cloudant_document(
                        facilitator_database, _fc_phase["_id"], _fc_phase
                    )  # Update phase for the facilitator

            # Get or create  activity
            new_activity = activity[0].copy()
            del new_activity["_id"]
            del new_activity["_rev"]
            new_activity["administrative_level_id"] = administrative_level["id"]
            new_activity["project_id"] = project[0]["_id"]
            new_activity["phase_id"] = fc_phase[0]["_id"]
            new_activity["sql_id"] = task_model.activity.id  # Add sql_id

            # fc_activity = facilitator_database.get_query_result(new_activity)[0]

            # Search activity by id
            fc_activity = facilitator_database.get_query_result(
                {
                    "administrative_level_id": administrative_level["id"],
                    "project_id": project[0]["_id"],
                    "phase_id": fc_phase[0]["_id"],
                    "type": new_activity["type"],
                    "sql_id": task_model.activity.id,
                }
            )[0]
            if len(fc_activity) < 1:  # if no activity find by "Search activity by id"
                # Search activity by order
                fc_activity = facilitator_database.get_query_result(
                    {
                        "administrative_level_id": administrative_level["id"],
                        "project_id": project[0]["_id"],
                        "phase_id": fc_phase[0]["_id"],
                        "type": new_activity["type"],
                        "order": new_activity["order"],
                    }
                )[0]

            # Check if the activity was found
            if len(fc_activity) < 1:
                # create the activity
                nsc.create_document(facilitator_database, new_activity)
                # Get activity
                fc_activity = facilitator_database.get_query_result(new_activity)[0]
            else:
                # Update activity if it exists
                _fc_activity = fc_activity[0].copy()
                _fc_activity["name"] = task_model.activity.name
                _fc_activity["description"] = task_model.activity.description
                _fc_activity["order"] = task_model.activity.order
                _fc_activity["total_tasks"] = task_model.activity.total_tasks
                _fc_activity["sql_id"] = (
                    task_model.activity.id
                )  # update doc by adding sql_id

                if _fc_activity != fc_activity[0]:
                    nsc.update_cloudant_document(
                        facilitator_database, _fc_activity["_id"], _fc_activity
                    )  # Update activity for the facilitator

            # Get or create  task
            new_task = task[0].copy()
            del new_task["_id"]
            del new_task["_rev"]
            new_task["administrative_level_id"] = administrative_level["id"]
            new_task["administrative_level_name"] = administrative_level["name"]
            new_task["project_id"] = project[0]["_id"]
            new_task["phase_id"] = fc_phase[0]["_id"]
            new_task["activity_id"] = fc_activity[0]["_id"]
            new_task["sql_id"] = task_model.id  # Add sql_id

            # fc_task = facilitator_database.get_query_result(new_task)[0]

            # Search task include id
            fc_task = facilitator_database.get_query_result(
                {
                    "administrative_level_id": administrative_level["id"],
                    "project_id": project[0]["_id"],
                    "phase_id": fc_phase[0]["_id"],
                    "activity_id": fc_activity[0]["_id"],
                    "type": new_task["type"],
                    "sql_id": task_model.id,
                }
            )[0]
            if len(fc_task) < 1:  # if no task find by "Search task by id"
                # Search task by order
                fc_task = facilitator_database.get_query_result(
                    {
                        "administrative_level_id": administrative_level["id"],
                        "project_id": project[0]["_id"],
                        "phase_id": fc_phase[0]["_id"],
                        "activity_id": fc_activity[0]["_id"],
                        "type": new_task["type"],
                        "order": new_task["order"],
                    }
                )[0]

            # Check if the task was found
            if len(fc_task) < 1:
                # create the task
                new_task["completed_date"] = None  # Add completed_date
                new_task["last_updated"] = None  # Add last_updated
                new_task["attachments"] = merge_attachments(
                    new_task.get("attachments"), []
                )
                nsc.create_document(facilitator_database, new_task)
                # Get activity
                fc_task = facilitator_database.get_query_result(new_task)[0]
                # print(fc_task)
            else:
                # Update task if it exists
                _fc_task = fc_task[0].copy()
                _fc_task["name"] = task_model.name
                _fc_task["description"] = task_model.description
                _fc_task["phase_name"] = task_model.phase.name
                _fc_task["activity_name"] = task_model.activity.name
                _fc_task["administrative_level_name"] = administrative_level["name"]
                if task_model.form:
                    _fc_task["form"] = task_model.form
                    print("-----------------in form")
                    # quick hack
                    # TO DO: del and move the logic elsewhere
                elif new_task.get("form"):
                    _fc_task["form"] = new_task.get("form")
                _fc_task["attachments"] = merge_attachments(
                    new_task.get("attachments"), fc_task[0].get("attachments")
                )
                _fc_task["order"] = task_model.order
                _fc_task["sql_id"] = task_model.id  # update doc by adding sql_id
                _fc_task["support_attachments"] = new_task.get("support_attachments")

                # Start management of the dates of the last update and completed

                datetime_now = datetime.now()
                datetime_str = f"{str(datetime_now.year)}-{str(datetime_now.month)}-{str(datetime_now.day)} {str(datetime_now.hour)}:{str(datetime_now.minute)}:{str(datetime_now.second)}"

                if not _fc_task.get("last_updated"):
                    if _fc_task.get("completed"):
                        _fc_task["last_updated"] = (
                            datetime_str  # update doc by adding last_updated
                        )
                    else:
                        _fc_task["last_updated"] = (
                            "0000-00-00 00:00:00"  # update doc by adding last_updated
                        )

                if not _fc_task.get("completed_date"):
                    if _fc_task.get("completed"):
                        _fc_task["completed_date"] = (
                            datetime_str  # update doc by adding completed_date
                        )
                    else:
                        _fc_task["completed_date"] = (
                            "0000-00-00 00:00:00"  # update doc by adding completed_date
                        )

                # End management of the dates of the last update and completed

                # an unchanged document is not written: it would be sent again to the
                # phone and could conflict with the work done offline
                if _fc_task != fc_task[0]:
                    nsc.update_cloudant_document(
                        facilitator_database, _fc_task["_id"], _fc_task
                    )  # Update task for the facilitator
            print(administrative_level)


def add_news_attr_to_doc(db_name, objects_list, attrs_to_add=["sql_id"]):
    nsc = NoSQLClient()
    db = nsc.get_db(db_name)

    nsc = NoSQLClient()
    for obj in objects_list:
        docs = db.get_query_result({"_id": obj.couch_id})[0]
        if len(docs) > 0:
            doc = docs[0].copy()
            for attr in attrs_to_add:
                if attr == "sql_id":
                    doc[attr] = obj.id  # update doc by adding sql_id
                elif attr in ["completed_date", "last_updated"]:
                    doc[attr] = "0000-00-00 00:00:00"
            nsc.update_cloudant_document(
                db, doc["_id"], doc
            )  # Update doc of process_design


def over_documents(develop_mode=False, training_mode=False):
    """Method to override the documents by adding 'sql_id' by default"""
    phases = Phase.objects.all()
    activities = Activity.objects.all()
    tasks = Task.objects.all().prefetch_related()
    projects = Project.objects.all()

    print("Syncing: phases - process_design")
    add_news_attr_to_doc("process_design", phases)

    print("Syncing: activities - process_design")
    add_news_attr_to_doc("process_design", activities)

    print("Syncing: tasks - process_design")
    add_news_attr_to_doc("process_design", tasks)

    print("Syncing: projects - process_design")
    add_news_attr_to_doc("process_design", projects)

    for task in tasks:
        print("syncing: ", task.phase.order, task.activity.order, task.order)
        create_task_all_facilitators(
            "process_design", task, develop_mode, training_mode
        )


def over_documents_to_add_completed_date_and_last_updated_attrs(
    develop_mode=False, training_mode=False
):
    """Method to override the documents by adding 'completed_date' and 'last_updated' attributes"""

    tasks = Task.objects.all().prefetch_related()

    print("Syncing: tasks - process_design")
    add_news_attr_to_doc("process_design", tasks, ["completed_date", "last_updated"])

    for task in tasks:
        print("syncing: ", task.phase.order, task.activity.order, task.order)
        create_task_all_facilitators(
            "process_design", task, develop_mode, training_mode
        )


def add_news_attrs_to_facilitators():
    nsc = NoSQLClient()
    facilitators = Facilitator.objects.all()
    print("Wait...")
    for facilitator in facilitators:
        facilitator_database = nsc.get_db(facilitator.no_sql_db_name)
        docs = facilitator_database.get_query_result({"type": "facilitator"})[:]
        if docs:
            doc = docs[0].copy()
            doc["sql_id"] = facilitator.id
            doc["develop_mode"] = facilitator.develop_mode
            doc["training_mode"] = facilitator.training_mode

            nsc.update_cloudant_document(facilitator_database, doc["_id"], doc)
    print("")
    print("Done!")


def create_task_one_facilitator(database, task_model, no_sql_db):
    facilitators = Facilitator.objects.filter(no_sql_db_name=no_sql_db)
    nsc = NoSQLClient()
    nsc_database = nsc.get_db(database)
    task = nsc_database.get_query_result({"_id": task_model.couch_id})[0]
    activity = nsc_database.get_query_result({"_id": task_model.activity.couch_id})[0]
    phase = nsc_database.get_query_result({"_id": task_model.phase.couch_id})[0]
    project = nsc_database.get_query_result({"_id": task_model.project.couch_id})[0]
    for facilitator in facilitators:
        facilitator_database = nsc.get_db(facilitator.no_sql_db_name)
        print(facilitator.no_sql_db_name, facilitator.username)
        facilitator_administrative_levels = facilitator_database.get_query_result(
            {"type": "facilitator"}
        )[0]
        fc_project = facilitator_database.get_query_result(
            {"type": "project", "name": project[0]["name"]}
        )[0]

        # check if the project exists
        if not fc_project:
            # create the project on the facilitator database
            nsc.create_document(facilitator_database, project[0])

        # Iterate every administrative level assigned to the facilitator
        for administrative_level in facilitator_administrative_levels[0][
            "administrative_levels"
        ]:
            # Get phase
            new_phase = phase[0].copy()
            del new_phase["_id"]
            del new_phase["_rev"]
            new_phase["administrative_level_id"] = administrative_level["id"]
            new_phase["project_id"] = project[0]["_id"]
            fc_phase = facilitator_database.get_query_result(new_phase)[0]
            # Check if the phase was found
            if len(fc_phase) < 1:
                # create the phase
                nsc.create_document(facilitator_database, new_phase)
                # Get phase
                fc_phase = facilitator_database.get_query_result(new_phase)[0]

            # Get or create  activity
            new_activity = activity[0].copy()
            del new_activity["_id"]
            del new_activity["_rev"]
            new_activity["administrative_level_id"] = administrative_level["id"]
            new_activity["project_id"] = project[0]["_id"]
            new_activity["phase_id"] = fc_phase[0]["_id"]

            fc_activity = facilitator_database.get_query_result(new_activity)[0]

            # Check if the activity was found
            if len(fc_activity) < 1:
                # create the activity
                nsc.create_document(facilitator_database, new_activity)
                # Get activity
                fc_activity = facilitator_database.get_query_result(new_activity)[0]

            # Get or create  task
            new_task = task[0].copy()
            del new_task["_id"]
            del new_task["_rev"]
            new_task["administrative_level_id"] = administrative_level["id"]
            new_task["administrative_level_name"] = administrative_level["name"]
            new_task["project_id"] = project[0]["_id"]
            new_task["phase_id"] = fc_phase[0]["_id"]
            new_task["activity_id"] = fc_activity[0]["_id"]

            fc_task = facilitator_database.get_query_result(new_task)[0]

            # Check if the task was found
            if len(fc_task) < 1:
                # create the activity
                nsc.create_document(facilitator_database, new_task)
                # Get activity
                fc_task = facilitator_database.get_query_result(new_task)[0]
            print(fc_task)
            print(administrative_level)


# from dashboard.utils import sync_tasks
def sync_tasks(
    develop_mode=False, training_mode=False, no_sql_db=False, fc_list=[], adm_list=[]
):
    start_date = datetime.now()
    tasks = Task.objects.all().prefetch_related()
    for task in tasks:
        print("syncing: ", task.phase.order, task.activity.order, task.order)
        # if no_sql_db:
        #     create_task_one_facilitator("process_design", task, no_sql_db)
        # else:
        #     create_task_all_facilitators("process_design", task, develop_mode, training_mode)
        create_task_all_facilitators(
            "process_design",
            task,
            develop_mode,
            training_mode,
            no_sql_db,
            fc_list,
            adm_list,
        )
    end_date = datetime.now()
    print(f"****************duration : {end_date - start_date}****************")


def sync_last_n_tasks(
    develop_mode=False, training_mode=False, no_sql_db=False, task_number=None
):
    if not task_number:
        print("task_number not specify")
        return

    tasks = Task.objects.all().order_by("-id")[:task_number][::-1]
    for task in tasks:
        print("-----syncing: ", task.name)
        create_task_all_facilitators(
            "process_design", task, develop_mode, training_mode, no_sql_db
        )


# from dashboard.utils import sync_tasks_by_id
# sync_tasks_by_id(no_sql_db="facilitator_1688731090", list_tasks_id=[13])
def sync_tasks_by_id(
    develop_mode=False, training_mode=False, no_sql_db=False, list_tasks_id=[]
):
    if not list_tasks_id:
        print("no tasks id provided")
        return
    tasks = Task.objects.filter(id__in=list_tasks_id)
    for task in tasks:
        print("-----syncing: ", task.name)
        create_task_all_facilitators(
            "process_design", task, develop_mode, training_mode, no_sql_db
        )


def sync_tasks_tasks_by_putting_unfinished_those_which_do_not_have_the_attachments(
    develop_mode=False, training_mode=False, no_sql_db=False
):
    if no_sql_db:
        facilitators = Facilitator.objects.filter(
            develop_mode=develop_mode,
            training_mode=training_mode,
            no_sql_db_name=no_sql_db,
        )
    else:
        facilitators = Facilitator.objects.filter(
            develop_mode=develop_mode, training_mode=training_mode
        )

    nsc = NoSQLClient()
    for facilitator in facilitators:
        facilitator_database = nsc.get_db(facilitator.no_sql_db_name)
        print(facilitator.no_sql_db_name, facilitator.username)
        # fc_tasks = facilitator_database.get_query_result({"type": "task"})[:]
        fc_tasks = facilitator_database.all_docs(include_docs=True)["rows"]

        for _task in fc_tasks:
            task = _task.get("doc")
            if (
                task.get("type") == "task"
                and task.get("completed")
                and task.get("support_attachments")
            ):
                attachments = task["attachments"]
                all_attachs_filled = True

                for att in attachments:
                    if not att.get("attachment") or (
                        att.get("attachment")
                        and "file:///data" in att.get("attachment").get("uri")
                    ):
                        all_attachs_filled = False

                if not all_attachs_filled:
                    task["completed"] = False
                    nsc.update_cloudant_document(
                        facilitator_database, task["_id"], task
                    )  # Update task for the facilitator
                    print(task)


# from dashboard.utils import reset_tasks
def reset_tasks():
    projects = Project.objects.all()
    projects.update(couch_id="")
    phases = Phase.objects.all()
    phases.update(couch_id="")
    activities = Activity.objects.all()
    activities.update(couch_id="")
    tasks = Task.objects.all()
    tasks.update(couch_id="")

    for project in projects:
        project.save()

    for phase in phases:
        phase.save()

    for activity in activities:
        activity.save()

    for task in tasks:
        task.save()


def create_training_facilitators(start=1, amount=1, *, password):
    count = start
    while count <= amount:
        facilitator = Facilitator(
            username="training" + str(count),
            # hashed here: save() only hashes a password changed after __init__
            password=make_password(password),
            active=True,
            training_mode=True,
        )
        facilitator.save(replicate_design=False)
        doc = {
            "name": "Training Acccount",
            "email": "training@test.com",
            "phone": "123456",
            "administrative_levels": [
                {"name": "SANFATOUTE CENTRE", "id": "7e15f10d6da4ede08fa6a6810300c9ad"}
            ],
            "type": "facilitator",
        }
        nsc = NoSQLClient()
        facilitator_database = nsc.get_db(facilitator.no_sql_db_name)
        nsc.create_document(facilitator_database, doc)
        count = count + 1
        print(count)
    return True


# TODO: Test this well
def delete_training_facilitators():
    training_facilitators = Facilitator.objects.filter(training_mode=True)
    nsc = NoSQLClient()
    for facilitator in training_facilitators:
        nsc.delete_db(facilitator.no_sql_db_name)
        nsc.delete_user(facilitator.no_sql_user)
        facilitator.delete()
    return True


def clear_facilitator_database(develop_mode=False, training_mode=False):
    facilitators = Facilitator.objects.filter(
        develop_mode=develop_mode, training_mode=training_mode
    )
    nsc = NoSQLClient()
    for facilitator in facilitators:
        print(facilitator)
        nsc_database = nsc.get_db(facilitator.no_sql_db_name)
        phases = nsc_database.get_query_result({"type": "phase"})
        for phase in phases:
            nsc.delete_document(nsc_database, phase["_id"])
        activities = nsc_database.get_query_result({"type": "activity"})
        for activity in activities:
            nsc.delete_document(nsc_database, activity["_id"])
        tasks = nsc_database.get_query_result({"type": "task"})
        for task in tasks:
            nsc.delete_document(nsc_database, task["_id"])
        projects = nsc_database.get_query_result({"type": "project"})
        for project in projects:
            nsc.delete_document(nsc_database, project["_id"])


def clear_facilitator_documents_tasks_by_administrativelevels(
    no_sql_db, administrativelevels_ids=[]
):
    facilitators = Facilitator.objects.filter(no_sql_db_name=no_sql_db)
    nsc = NoSQLClient()
    for facilitator in facilitators:
        print()
        print(facilitator)
        nsc_database = nsc.get_db(facilitator.no_sql_db_name)
        facilitator_doc = nsc_database[
            nsc_database.get_query_result({"type": "facilitator"})[:][0]["_id"]
        ]
        administrative_levels = facilitator_doc["administrative_levels"]
        _administrative_levels = []
        print(administrative_levels)
        for adl_id in administrativelevels_ids:
            phases = nsc_database.get_query_result(
                {"type": "phase", "administrative_level_id": adl_id}
            )
            for phase in phases:
                nsc.delete_document(nsc_database, phase["_id"])
            activities = nsc_database.get_query_result(
                {"type": "activity", "administrative_level_id": adl_id}
            )
            for activity in activities:
                nsc.delete_document(nsc_database, activity["_id"])
            tasks = nsc_database.get_query_result(
                {"type": "task", "administrative_level_id": adl_id}
            )
            for task in tasks:
                nsc.delete_document(nsc_database, task["_id"])

            for i in range(len(administrative_levels)):
                if administrative_levels[i]["id"] == adl_id:
                    continue
                _administrative_levels.append(administrative_levels[i])
        print(_administrative_levels)
        doc = {"administrative_levels": _administrative_levels}
        nsc.update_doc(nsc_database, facilitator_doc["_id"], doc)


def sync_geographicalunits_with_cvd_on_facilittor(
    develop_mode=False, training_mode=False, no_sql_db=False
):
    if no_sql_db:
        facilitators = Facilitator.objects.filter(
            develop_mode=develop_mode,
            training_mode=training_mode,
            no_sql_db_name=no_sql_db,
        )
    else:
        facilitators = Facilitator.objects.filter(
            develop_mode=develop_mode, training_mode=training_mode
        )

    nsc = NoSQLClient()
    for facilitator in facilitators:
        facilitator_database = nsc.get_db(facilitator.no_sql_db_name)
        print(facilitator.no_sql_db_name, facilitator.username)
        doc_facilitator = facilitator_database.get_query_result(
            {"type": "facilitator"}
        )[:][0]

        geographical_units = []
        for administrativelevel in doc_facilitator["administrative_levels"]:
            try:
                administrativelevel_obj = (
                    administrativelevels_models.AdministrativeLevel.objects.using(
                        "mis"
                    ).get(id=int(administrativelevel["id"]))
                )
                if administrativelevel_obj.geographical_unit:
                    geographical_unit_id_exists = False
                    for i in range(len(geographical_units)):
                        if (
                            geographical_units[i]
                            and geographical_units[i].get("sql_id")
                            and str(geographical_units[i].get("sql_id"))
                            == str(administrativelevel_obj.geographical_unit_id)
                        ):
                            geographical_unit_id_exists = True
                    if not geographical_unit_id_exists:
                        geographical_units.append(
                            {
                                "sql_id": str(
                                    administrativelevel_obj.geographical_unit_id
                                ),
                                "name": administrativelevel_obj.geographical_unit.get_name(),
                                "villages": [],
                                "cvd_groups": [],
                            }
                        )

                    for i in range(len(geographical_units)):
                        if (
                            geographical_units[i]
                            and geographical_units[i].get("sql_id")
                            and str(geographical_units[i].get("sql_id"))
                            == str(administrativelevel_obj.geographical_unit_id)
                        ):
                            villages = geographical_units[i].get("villages")
                            villages.append(str(administrativelevel_obj.id))
                            geographical_units[i]["villages"] = list(set(villages))

                            # CVD
                            if administrativelevel_obj.cvd:
                                cvd_id_exists = False
                                for a in range(
                                    len(geographical_units[i].get("cvd_groups"))
                                ):
                                    if str(
                                        geographical_units[i]
                                        .get("cvd_groups")[a]
                                        .get("sql_id")
                                    ) == str(administrativelevel_obj.cvd_id):
                                        cvd_id_exists = True
                                if not cvd_id_exists:
                                    geographical_units[i].get("cvd_groups").append(
                                        {
                                            "sql_id": str(
                                                administrativelevel_obj.cvd_id
                                            ),
                                            "name": administrativelevel_obj.cvd.get_name(),
                                            "villages": [
                                                str(administrativelevel_obj.id)
                                            ],
                                        }
                                    )

                                for a in range(
                                    len(geographical_units[i].get("cvd_groups"))
                                ):
                                    if str(
                                        geographical_units[i]
                                        .get("cvd_groups")[a]
                                        .get("sql_id")
                                    ) == str(administrativelevel_obj.cvd_id):
                                        villages = (
                                            geographical_units[i]
                                            .get("cvd_groups")[a]
                                            .get("villages")
                                        )
                                        villages.append(str(administrativelevel_obj.id))
                                        geographical_units[i].get("cvd_groups")[a][
                                            "villages"
                                        ] = list(set(villages))

                            # End CVD
                else:
                    print("pass")

            except Exception as exc:
                print()
                print(
                    administrativelevel["id"],
                    administrativelevel["name"],
                    ": ",
                    exc.__str__(),
                )
                print()

        doc_facilitator["geographical_units"] = geographical_units

        nsc.update_cloudant_document(
            facilitator_database, doc_facilitator["_id"], doc_facilitator
        )

        print(geographical_units)
        print()
        print()


def sort_months_dict(months_dict, request=None):
    # Sort the months chronologically
    if request and request.LANGUAGE_CODE == "fr":
        sorted_months_keys = sorted(
            months_dict.keys(),
            key=lambda x: (
                int(x.split()[1]),
                [
                    "janvier",
                    "février",
                    "mars",
                    "avril",
                    "mai",
                    "juin",
                    "juillet",
                    "août",
                    "septembre",
                    "octobre",
                    "novembre",
                    "décembre",
                ].index(x.split()[0].lower()),
            ),
        )
    else:
        sorted_months_keys = sorted(
            months_dict.keys(), key=lambda x: datetime.strptime(x, "%B %Y")
        )
    # Create an ordered dictionary with sorted months
    sorted_months = OrderedDict(
        (month, months_dict[month]) for month in sorted_months_keys
    )
    return sorted_months


def make_uncomplete_tasks_with_no_sync_proof(
    develop_mode=False, training_mode=False, no_sql_db=False, special_task_sql_id=[]
):
    if no_sql_db:
        facilitators = Facilitator.objects.filter(
            develop_mode=develop_mode,
            training_mode=training_mode,
            no_sql_db_name=no_sql_db,
        )
    else:
        facilitators = Facilitator.objects.filter(
            develop_mode=develop_mode, training_mode=training_mode
        )
    nsc = NoSQLClient()
    for facilitator in facilitators:
        facilitator_database = nsc.get_db(facilitator.no_sql_db_name)
        tasks = facilitator_database.get_query_result(
            {"type": "task", "completed": True, "support_attachments": True}
        )
        for task in tasks:
            # exclude processing specials tasks
            if special_task_sql_id and task["sql_id"] in special_task_sql_id:
                break

            attachments = task["attachments"]
            all_attachs_filled = True

            for att in attachments:
                if (
                    not att.get("attachment")
                    or not (isinstance(att.get("attachment"), dict))
                    or (
                        isinstance(att.get("attachment"), dict)
                        and "file:///data" in att.get("attachment").get("uri")
                    )
                ):
                    all_attachs_filled = False
                    break

            if not all_attachs_filled:
                task["completed"] = False
                task["completed_date"] = "0000-00-00 00:00:00"
                datetime_now = datetime.now()
                datetime_str = f"{str(datetime_now.year)}-{str(datetime_now.month)}-{str(datetime_now.day)} {str(datetime_now.hour)}:{str(datetime_now.minute)}:{str(datetime_now.second)}"
                task["last_updated"] = datetime_str
                nsc.update_cloudant_document(facilitator_database, task["_id"], task)
                print(task)


def get_first_word(sentence):
    words = sentence.split()
    if words:
        return words[0]
    else:
        return None


# def get_active_facilitators_monthly(list_facilitators):
#     # Create a dictionary to store the count of active facilitators for each month
#     active_facilitators_monthly = defaultdict(int)
#     for facilitator in list_facilitators:
#             monthly_activity = facilitator.get_monthly_activity()

#             # Increment the count for each month with at least one task update
#             for month, task_count in monthly_activity.items():
#                 if task_count > 0:
#                     active_facilitators_monthly[month] += 1

#     return dict(active_facilitators_monthly)
