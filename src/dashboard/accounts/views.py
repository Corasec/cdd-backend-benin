from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.models import User
from django.urls import reverse_lazy
from django.views import generic

from authentication.permissions import AdminPermissionRequiredMixin, role_name
from dashboard.accounts.forms import AccountForm
from dashboard.mixins import PageMixin

LIST_URL = reverse_lazy("dashboard:accounts:list")


class AccountMixin(PageMixin, LoginRequiredMixin, AdminPermissionRequiredMixin):
    active_level1 = "accounts"


class AccountListView(AccountMixin, generic.ListView):
    template_name = "accounts/list.html"
    title = "Comptes du tableau de bord"
    breadcrumb = [{"url": "", "title": title}]
    queryset = User.objects.prefetch_related("groups").order_by("last_name", "email")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        for account in context["object_list"]:
            account._dashboard_groups = {group.name for group in account.groups.all()}
            account.role = role_name(account)
            account.editable = (
                self.request.user.is_superuser or not account.is_superuser
            )
        return context


class AccountFormMixin(AccountMixin):
    template_name = "process/form.html"
    form_class = AccountForm
    success_url = LIST_URL
    extra_context = {"back_url": LIST_URL}

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "user": self.request.user}

    def form_valid(self, form):
        response = super().form_valid(form)
        if self.object == self.request.user:
            # changing one's own password does not end the session
            update_session_auth_hash(self.request, self.object)
        messages.success(self.request, f"Compte {self.object.email} enregistré.")
        return response


class CreateAccountView(AccountFormMixin, generic.CreateView):
    title = "Créer un compte"
    breadcrumb = [
        {"url": LIST_URL, "title": "Comptes"},
        {"url": "", "title": title},
    ]


class UpdateAccountView(AccountFormMixin, generic.UpdateView):
    title = "Modifier le compte"
    breadcrumb = [
        {"url": LIST_URL, "title": "Comptes"},
        {"url": "", "title": title},
    ]

    def get_queryset(self):
        # an administrator cannot take over the account of a superuser
        if self.request.user.is_superuser:
            return User.objects.all()
        return User.objects.filter(is_superuser=False)
