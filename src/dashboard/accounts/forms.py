from django import forms
from django.contrib.auth.models import Group, User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext, gettext_lazy

from authentication.permissions import ADMIN, STAFF

ROLES = [
    (STAFF, gettext_lazy("Consultation : voit tout, ne modifie rien")),
    (ADMIN, gettext_lazy("Administrateur : voit et modifie tout")),
    ("", gettext_lazy("Aucun accès")),
]


def set_role(user, role):
    """`role`: a group, or an empty text. The other groups of an old account are kept."""
    user.groups.remove(*Group.objects.filter(name__in=[ADMIN, STAFF]))
    if role:
        user.groups.add(Group.objects.get(name=role))


class AccountForm(forms.ModelForm):
    """An account of the dashboard. The email is the login."""

    role = forms.ChoiceField(
        label=gettext_lazy("Rôle"), choices=ROLES, required=False, initial=STAFF
    )
    password = forms.CharField(
        label=gettext_lazy("Mot de passe"),
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text=gettext_lazy("Au moins 8 caractères, pas uniquement des chiffres."),
    )

    class Meta:
        model = User
        fields = ["first_name", "last_name", "email", "role", "password", "is_active"]
        labels = {
            "first_name": gettext_lazy("Prénoms"),
            "last_name": gettext_lazy("Nom"),
            "email": gettext_lazy("E-mail (identifiant de connexion)"),
            "is_active": gettext_lazy("Compte actif"),
        }
        help_texts = {
            "is_active": gettext_lazy("Décocher au lieu de supprimer un compte.")
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].required = True
        if self.instance.pk:
            groups = set(self.instance.groups.values_list("name", flat=True))
            self.initial["role"] = next((r for r in (ADMIN, STAFF) if r in groups), "")
            self.fields["password"].required = False
            self.fields["password"].label = gettext("Nouveau mot de passe")
            self.fields["password"].help_text = gettext("Laisser vide pour le garder.")
        # nobody can lose their own access by mistake
        if self.instance.is_superuser or self.instance == user:
            del self.fields["role"]
        if self.instance == user:
            del self.fields["is_active"]

    def clean_email(self):
        email = self.cleaned_data["email"].strip()
        others = User.objects.exclude(pk=self.instance.pk)
        if (
            others.filter(email__iexact=email).exists()
            or others.filter(username__iexact=email).exists()
        ):
            raise ValidationError(gettext("Un compte utilise déjà cet e-mail."))
        return email

    def clean_password(self):
        password = self.cleaned_data["password"]
        if password:
            validate_password(password)
        return password

    @transaction.atomic
    def save(self):
        # `password` is a field of the model: the text must never be saved as it is
        password = self.cleaned_data["password"]
        user = self.instance
        if password:
            user.set_password(password)
        else:
            user.password = User.objects.values_list("password", flat=True).get(
                pk=user.pk
            )
        if not user.pk:
            user.username = user.email
        user.save()
        if "role" in self.fields:
            set_role(user, self.cleaned_data["role"])
        return user


class BulkForm(forms.Form):
    """The same change for several accounts."""

    DELETE = "delete"
    ROLES = {"staff": STAFF, "admin": ADMIN, "none": ""}

    accounts = forms.ModelMultipleChoiceField(
        queryset=None,
        error_messages={
            "required": gettext_lazy("Cochez au moins un compte."),
            "invalid_choice": gettext_lazy("Un des comptes ne peut pas être modifié."),
        },
    )
    action = forms.ChoiceField(
        choices=[
            ("", gettext_lazy("Choisir une action")),
            ("staff", gettext_lazy("Donner le rôle Consultation")),
            ("admin", gettext_lazy("Donner le rôle Administrateur")),
            ("none", gettext_lazy("Retirer l'accès")),
            (DELETE, gettext_lazy("Supprimer les comptes")),
        ],
        error_messages={"required": gettext_lazy("Choisissez une action.")},
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["accounts"].queryset = get_selectable(user)

    def clean(self):
        data = super().clean()
        accounts = data.get("accounts") or []
        if data.get("action") in self.ROLES and any(a.is_superuser for a in accounts):
            raise ValidationError(
                gettext("Le rôle d'un administrateur principal ne change pas ici.")
            )
        return data


def get_selectable(user):
    """Nobody changes their own access, or the account of a superuser without being one."""
    accounts = User.objects.exclude(pk=user.pk)
    if not user.is_superuser:
        accounts = accounts.filter(is_superuser=False)
    return accounts.order_by("last_name", "email")
