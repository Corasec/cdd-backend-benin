let ancestors = [];
let selected_regions = [];
let selected_regions_json = [];
let adv_level = Object.values(TEXTS.levels);

$("#id_administrative_level").val(null).trigger('change.select2');

function toggleAddButton() {
    if ($("select.region:first").val()) {
        $('#add').prop('disabled', false);
    } else {
        $('#add').prop('disabled', true);
    }
}

function toggleSubmitButton() {
    if (selected_regions.length > 0) {
        $('#submit').prop('disabled', false);
    } else {
        $('#submit').prop('disabled', true);
        toggleAddButton();
    }
}

function changeRegionTrigger(url, placeholder) {
    $(document).on("change", ".region", function () {
        loadNextLevelRegions($(this), url, placeholder);
    });
}

function saveSelectedLevels() {
    $("#id_administrative_levels").val(JSON.stringify(selected_regions_json));
}

function addLevel(id, name, type) {
    // each locality only once
    if (!id || selected_regions.indexOf(id) !== -1) {
        return;
    }
    selected_regions.push(id);
    selected_regions_json.push({"name": name, "id": id});
    // text(): a name may contain an apostrophe or any other character
    getGroup(type).append(
        $("<span class='tag'></span>").append(
            $("<span></span>").text(name),
            $("<button type='button' class='remove-region'>×</button>")
                .attr({title: TEXTS.remove, "aria-label": TEXTS.remove + " " + name, value: id})
        )
    );
}

// one line by type of locality, the smallest localities first
function getGroup(type) {
    const order = String(4 - adv_level.indexOf(type));
    let group = $("#selected_regions").children().filter((_, line) => line.dataset.order === order);
    if (!group.length) {
        group = $("<div class='tags'></div>").attr("data-order", order).css("order", order).append(
            $("<b></b>").text(type || "")
        );
        $("#selected_regions").append(group);
    }
    return group;
}

// the localities already chosen, when the page opens
function showSelectedLevels(levels) {
    levels.forEach(function (level) {
        addLevel(level.id, level.name, TEXTS.levels[level.type]);
    });
    saveSelectedLevels();
}

$(document).on("click", "#add", function () {
    $("select.region").each(function (index) {
        let selected = $(this).find("option:selected");
        addLevel($(this).val(), selected.text(), adv_level[index]);
    });
    saveSelectedLevels();
    toggleSubmitButton();
});

$(document).on("click", ".remove-region", function () {
    let administrative_id = $(this).attr('value');
    const group = $(this).closest('.tags');
    $(this).parent().remove();
    if (!group.find('.tag').length) group.remove();
    selected_regions = $.grep(selected_regions, function (e) {
        return e !== administrative_id;
    });
    selected_regions_json = $.grep(selected_regions_json, function (e) {
        return e.id !== administrative_id;
    });
    $("#id_administrative_levels").val(JSON.stringify(selected_regions_json));
    toggleSubmitButton();
});

function loadNextLevelRegions(current_level, url, placeholder) {
    let current_level_val = current_level.val();
    if (current_level_val !== '') {
        let select_region = $(".region");
        select_region.attr('disabled', true);
        $.ajax({
            type: 'GET',
            url: url,
            data: {
                parent_id: current_level_val,
            },
            success: function (data) {
                if (data.length > 0) {
                    let id_select = 'id_' + slugify(data[0].administrative_level, '_');
                    let type = data[0].administrative_level;
                    let label = (TEXTS.levels[type] || type).toUpperCase();
                    let child;
                    let new_input = document.createElement('div');
                    new_input.className = 'form-group row dynamic-select';

                    let label_element = document.createElement('label');
                    label_element.className = 'col-md-3 col-form-label';
                    label_element.setAttribute('for', id_select);
                    label_element.innerHTML = label;
                    new_input.appendChild(label_element);

                    let div_element = document.createElement('div');
                    div_element.className = 'col-md-9';

                    let select_element = document.createElement('select');
                    select_element.className = 'form-control region';
                    // select_element.setAttribute("required", "");
                    select_element.setAttribute('id', id_select);
                    div_element.appendChild(select_element);

                    new_input.appendChild(div_element);
                    current_level.parent().parent().after(new_input);
                    child = current_level.closest('.form-group').next().find('.region');
                    child.select2({
                        allowClear: true,
                        placeholder: placeholder,
                        width: "100%",
                    });

                    let options = '<option value></option>';
                    $.each(data, function (index, value) {
                        let administrative_id = value.administrative_id;
                        let option = '<option id="' + administrative_id + '" value="' + administrative_id + '"';
                        if (ancestors.includes(administrative_id)) {
                            option += ' selected="selected">';
                            ancestors = ancestors.filter(function (ancestor) {
                                return ancestor !== administrative_id;
                            });
                        } else {
                            option += '>';
                        }
                        option += value.name + '</option>';
                        options += option

                    });
                    child.html(options);
                    child.trigger('change');
                    let child_val = child.val();
                    if (child_val !== '') {
                        child.val(child_val)
                    }
                }
            },
            error: function (data) {
                alert(error_server_message + "Error " + data.status);
            }
        }).done(function () {
                if (ancestors.length <= 1) {
                    select_region.attr('disabled', false);
                }
                toggleAddButton();
            }
        );
    } else {
        let next_selects = current_level.closest('.form-group').nextAll('.dynamic-select');
        $.each(next_selects, function (index, select) {
            select.remove();
        });
        toggleAddButton();
    }
}

function loadRegionSelectors(url) {
    let administrative_levels = $("#id_administrative_levels").val();
    $.ajax({
        type: 'GET',
        url: url,
        data: {
            administrative_id: administrative_levels,
        },
        success: function (data) {
            if (data.length > 0) {
                data = data.slice(1);
                data.push(administrative_levels);
                ancestors = data;
                loadNextLevelRegions($("select.region:last"), get_choices_url, choice_placeholder);
            }
        },
        error: function (data) {
            alert(error_server_message + "Error " + data.status);
        }
    });
}
