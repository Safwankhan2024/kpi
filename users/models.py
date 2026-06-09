from django.contrib.auth.models import AbstractUser
from django.db import models


class UserRole(models.TextChoices):
	ADMIN = "ADMIN", "Admin"
	PROJECT_MANAGER = "PROJECT_MANAGER", "Project Manager"
	DATA_ENTRY = "DATA_ENTRY", "Data Entry"
	VIEWER = "VIEWER", "Viewer"


class User(AbstractUser):
	role = models.CharField(
		max_length=32,
		choices=UserRole.choices,
		default=UserRole.VIEWER,
		db_index=True,
	)

	class Meta:
		ordering = ["username"]

	def __str__(self):
		return self.get_full_name() or self.username

