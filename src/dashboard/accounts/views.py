from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.models import User
from django.db import transaction
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.utils.translation import gettext, gettext_lazy, ngettext
from django.views import generic

from authentication.permissions import (
    AdminPermissionRequiredMixin,
    can_read,
    role_name,
)
from dashboard.accounts.forms import (
    AccountForm,
    BulkForm,
    get_selectable,
    set_role,
)
from dashboard.history.record import account_values, record
from dashboard.mixins import PageMixin
from dashboard.models import Change

LIST_URL = reverse_lazy("dashboard:accounts:list")


class AccountMixin(PageMixin, LoginRequiredMixin, AdminPermissionRequiredMixin):
    active_level1 = "accounts"


class AccountListView(AccountMixin, generic.ListView):
    template_name = "accounts/list.html"
    title = gettext_lazy("Comptes du tableau de bord")
    breadcrumb = [{"url": "", "title": title}]
    queryset = User.objects.prefetch_related("groups").order_by("last_name", "email")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(
            form=BulkForm(user=self.request.user), **kwargs
        )
        selectable = set(get_selectable(self.request.user).values_list("pk", flat=True))
        for account in context["object_list"]:
            account._dashboard_groups = {group.name for group in account.groups.all()}
            account.role = role_name(account)
            account.has_access = can_read(account)
            account.selectable = account.pk in selectable
            account.editable = (
                self.request.user.is_superuser or not account.is_superuser
            )
        return context


class BulkAccountsView(AccountMixin, generic.TemplateView):
    """The first sending shows the accounts, the second one (`confirmed`) changes them."""

    template_name = "accounts/confirm.html"
    title = gettext_lazy("Modifier plusieurs comptes")
    breadcrumb = [
        {"url": LIST_URL, "title": gettext_lazy("Comptes")},
        {"url": "", "title": title},
    ]

    def get(self, request, *args, **kwargs):
        return redirect(LIST_URL)  # nothing is chosen, for example after a new login

    def post(self, request, *args, **kwargs):
        form = BulkForm(request.POST, user=request.user)
        if not form.is_valid():
            for errors in form.errors.values():
                messages.error(request, " ".join(errors), extra_tags="danger")
            return redirect(LIST_URL)
        accounts = list(form.cleaned_data["accounts"])
        action = form.cleaned_data["action"]
        if "confirmed" in request.POST:
            self.apply(accounts, action)
            return redirect(LIST_URL)
        return self.render_to_response(
            self.get_context_data(
                accounts=accounts,
                action=action,
                is_deletion=action == form.DELETE,
                question=self.get_question(action, len(accounts)),
            )
        )

    @staticmethod
    def get_question(action, count):
        texts = {
            "staff": ngettext(
                "Donner le rôle Consultation à {n} compte ?",
                "Donner le rôle Consultation à {n} comptes ?",
                count,
            ),
            "admin": ngettext(
                "Donner le rôle Administrateur à {n} compte ?",
                "Donner le rôle Administrateur à {n} comptes ?",
                count,
            ),
            "none": ngettext(
                "Retirer l'accès de {n} compte ?",
                "Retirer l'accès de {n} comptes ?",
                count,
            ),
            BulkForm.DELETE: ngettext(
                "Supprimer définitivement {n} compte ?",
                "Supprimer définitivement {n} comptes ?",
                count,
            ),
        }
        return texts[action].format(n=count)

    @transaction.atomic
    def apply(self, accounts, action):
        user = self.request.user
        for account in accounts:
            before = account_values(account)
            if action == BulkForm.DELETE:
                record(user, Change.DELETE, account, before)
                account.delete()
            else:
                set_role(account, BulkForm.ROLES[action])
                record(user, Change.UPDATE, account, before, account_values(account))
        count = len(accounts)
        if action == BulkForm.DELETE:
            text = ngettext("{n} compte supprimé.", "{n} comptes supprimés.", count)
        else:
            text = ngettext("{n} compte modifié.", "{n} comptes modifiés.", count)
        messages.success(self.request, text.format(n=count))


class AccountFormMixin(AccountMixin):
    template_name = "process/form.html"
    form_class = AccountForm
    success_url = LIST_URL
    extra_context = {"back_url": LIST_URL}

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "user": self.request.user}

    def form_valid(self, form):
        # the form has already changed `form.instance`
        old = User.objects.filter(pk=form.instance.pk).first()
        before = account_values(old) if old else {}
        response = super().form_valid(form)
        record(
            self.request.user,
            Change.UPDATE if old else Change.CREATE,
            self.object,
            before,
            account_values(self.object),
            new_password=bool(old and form.cleaned_data["password"]),
        )
        if self.object == self.request.user:
            # changing one's own password does not end the session
            update_session_auth_hash(self.request, self.object)
        messages.success(
            self.request,
            gettext("Compte {email} enregistré.").format(email=self.object.email),
        )
        return response


class CreateAccountView(AccountFormMixin, generic.CreateView):
    title = gettext_lazy("Créer un compte")
    breadcrumb = [
        {"url": LIST_URL, "title": gettext_lazy("Comptes")},
        {"url": "", "title": title},
    ]


class UpdateAccountView(AccountFormMixin, generic.UpdateView):
    title = gettext_lazy("Modifier le compte")
    breadcrumb = [
        {"url": LIST_URL, "title": gettext_lazy("Comptes")},
        {"url": "", "title": title},
    ]

    def get_queryset(self):
        # an administrator cannot take over the account of a superuser
        if self.request.user.is_superuser:
            return User.objects.all()
        return User.objects.filter(is_superuser=False)
