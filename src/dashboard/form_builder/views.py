from django.contrib.auth.mixins import LoginRequiredMixin
from django.views import generic
from django.views.decorators.http import require_POST
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy
from django.shortcuts import redirect, get_object_or_404
from dashboard.mixins import PageMixin
from process_manager.models import FormType, FormField
from dashboard.form_builder.forms import (
    FormTypeForm,
    UpdateFormTypeForm,
    FormFieldFormSet,
)
from django.contrib import messages

from authentication.permissions import (
    AdminPermissionRequiredMixin,
    admin_required,
)


class FormTypeListView(PageMixin, LoginRequiredMixin, generic.ListView):
    model = FormType
    queryset = FormType.objects.all()
    template_name = "form_builder/form/list.html"
    context_object_name = "forms"
    title = gettext_lazy("Forms")
    breadcrumb = [{"url": "", "title": title}]

    def get_queryset(self):
        return super().get_queryset()


class FormTypeListTableView(LoginRequiredMixin, generic.ListView):
    template_name = "form_builder/form/form_list.html"
    context_object_name = "forms"

    def get_results(self):
        return list(FormType.objects.all())

    def get_queryset(self):
        return self.get_results()


class FormTypeInline:
    """
    See https://www.letscodemore.com/blog/django-inline-formset-factory-with-examples/
    """

    form_class = FormTypeForm
    model = FormType
    template_name = "form_builder/form/create.html"

    def form_valid(self, form):
        named_formsets = self.get_named_formsets()
        if not all((x.is_valid() for x in named_formsets.values())):
            return self.render_to_response(self.get_context_data(form=form))

        self.object = form.save()

        # for every formset, attempt to find a specific formset save function. If not found, just save
        for name, formset in named_formsets.items():
            formset_save_func = getattr(self, "formset_{0}_valid".format(name), None)
            if formset_save_func is not None:
                formset_save_func(formset)
            else:
                formset.save()
        return redirect("dashboard:form_builder:list")

    def formset_form_fields_valid(self, formset):
        """
        Hook for custom formset saving. It is useful if you have multiple formsets
        So in case you have another formset, just declare another formset_{FORMSET}_valid method
        """
        form_fields = formset.save(commit=False)
        # add this 2 lines, if you have can_delete=True parameter
        # set in inlineformset_factory func
        for obj in formset.deleted_objects:
            obj.delete()
        for form_field in form_fields:
            # assign parent
            form_field.form = self.object
            form_field.save()


class CreateFormTypeView(
    FormTypeInline,
    PageMixin,
    LoginRequiredMixin,
    AdminPermissionRequiredMixin,
    generic.FormView,
):
    """
    See https://swapps.com/blog/working-with-nested-forms-with-django/
    https://www.imagescape.com/blog/multipage-forms-django/
    https://www.letscodemore.com/blog/django-inline-formset-factory-with-examples/
    """

    template_name = "form_builder/form/create.html"
    title = gettext_lazy("Create Form Type")
    active_level1 = "forms"
    form_class = FormTypeForm
    success_url = reverse_lazy("dashboard:form_builder:list")
    breadcrumb = [
        {
            "url": reverse_lazy("dashboard:form_builder:list"),
            "title": gettext_lazy("Form Types"),
        },
        {"url": "", "title": title},
    ]

    def get_context_data(self, **kwargs):
        # we need to overwrite get_context_data
        # to make sure that our formset is rendered
        ctx = super(CreateFormTypeView, self).get_context_data(**kwargs)
        ctx["named_formsets"] = self.get_named_formsets()
        return ctx

    def get_named_formsets(self):
        """
        If there are multiple formsets, you would extend the dictionary
        """
        if self.request.method == "GET":
            return {"form_fields": FormFieldFormSet(prefix="form_fields")}
        else:
            return {
                "form_fields": FormFieldFormSet(
                    self.request.POST or None, prefix="form_fields"
                )
            }


class UpdateFormTypeView(
    FormTypeInline,
    PageMixin,
    LoginRequiredMixin,
    AdminPermissionRequiredMixin,
    generic.UpdateView,
):
    model = FormType
    template_name = "form_builder/form/update.html"
    title = gettext_lazy("Edit Form")
    active_level1 = "forms"
    form_class = UpdateFormTypeForm
    breadcrumb = [
        {
            "url": reverse_lazy("dashboard:form_builder:list"),
            "title": gettext_lazy("Forms"),
        },
        {"url": "", "title": title},
    ]

    def get_context_data(self, **kwargs):
        ctx = super(UpdateFormTypeView, self).get_context_data(**kwargs)
        ctx["named_formsets"] = self.get_named_formsets()
        return ctx

    def get_named_formsets(self):
        """
        If there are multiple formsets, you would extend the dictionary
        """
        return {
            "form_fields": FormFieldFormSet(
                self.request.POST or None,
                self.request.FILES or None,
                instance=self.object,
                prefix="form_fields",
            )
        }


@admin_required
@require_POST
def delete_formfield(request, pk):
    """This functions is for custom added delete button functionality. If you don't want to use custom delete buttons than don't add this"""
    form_field = get_object_or_404(FormField, id=pk)
    form_id = form_field.form_id
    form_field.delete()
    messages.success(request, gettext_lazy("Form deleted successfully"))
    return redirect("dashboard:form_builder:update_form", pk=form_id)
