import uuid
from django.conf import settings
from django.db import models


class Notebook(models.Model):
    """This marker survives deleting all categories; do not reseed a used notebook."""
    owner = models.OneToOneField(settings.AUTH_USER_MODEL,on_delete=models.CASCADE)


class Category(models.Model):
    book = models.ForeignKey(Notebook,on_delete=models.CASCADE,related_name='categories')
    name = models.CharField(max_length=32)
    name_key = models.CharField(max_length=160)
    template = models.CharField(max_length=12)
    roll = models.BooleanField(default=False)
    measure = models.CharField(max_length=3,default='kg')
    archived = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=1)
    class Meta:
        ordering = ['pk']
        constraints = [models.UniqueConstraint(fields=['book','name_key'],name='book_unique_category_name')]


class PurchaseQuerySet(models.QuerySet):
    # The unfiltered manager is required for request replay and category-wide purges.
    def live(self):
        return self.filter(deleted_at__isnull=True)

    def trashed(self):
        return self.filter(deleted_at__isnull=False)


class Purchase(models.Model):
    objects = PurchaseQuerySet.as_manager()
    deleted_at = models.DateTimeField(null=True, blank=True, editable=False)
    category = models.ForeignKey(Category,on_delete=models.CASCADE,related_name='purchases')
    date = models.DateField()
    channel = models.CharField(max_length=50)
    promo = models.CharField(max_length=50,default='无活动')
    product = models.CharField(max_length=80,blank=True)
    entry_key = models.UUIDField(default=uuid.uuid4,editable=False)
    cents = models.PositiveBigIntegerField()
    spec = models.JSONField()  # Packaging as entered; no density assumption is persisted.
    unit = models.CharField(max_length=12)  # Unit selected for this purchase, independent of category.
    quantity = models.CharField(max_length=64)  # Exact decimal string, including migrated fractions.
    legacy_quantities = models.JSONField(default=dict)  # Historical packaging measurements only.
    version = models.PositiveIntegerField(default=1)
    class Meta:
        ordering = ['date','pk']
        constraints = [models.UniqueConstraint(fields=['category','entry_key'],name='book_unique_purchase_request')]
        indexes = [
            models.Index(fields=["category", "date"], name="book_cat_date_idx"),
            models.Index(fields=["-deleted_at", "-id"], condition=models.Q(deleted_at__isnull=False),
                         name="book_trash_date_idx"),
        ]


class Installation(models.Model):
    """Permanent first-owner claim state; deleting users must never reopen setup."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    nonce = models.CharField(max_length=64, blank=True, default='')
    completed_at = models.DateTimeField(null=True, blank=True)
