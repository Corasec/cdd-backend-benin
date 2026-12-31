<!-- Disable button on submit -->

function disableOnSubmit(selector) {
    selector.find(":submit").attr('disabled', 'disabled');
    selector.find(".disabled-on-submit").addClass('disabled');
    selector.find(".submit-spin").show();
}

$(".submit-spin").hide();

$("form").submit(function () {
    disableOnSubmit($(this))
});
// back to a page kept by the browser: its form can be sent again
window.addEventListener("pageshow", function (event) {
    if (event.persisted) $("form [type=submit]").prop("disabled", false);
});
$(".disabled-on-submit").click(function () {
    disableOnSubmit($("form"));
});
