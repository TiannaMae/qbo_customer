"""QBO AccountType / AccountSubType validation.

The lists here are the common subset documented at:
https://developer.intuit.com/app/developer/qbo/docs/api/accounting/most-commonly-used/account

Validation is advisory (warnings, not hard blocks).
"""

# AccountType -> set of valid AccountSubType values
VALID_SUBTYPES: dict[str, set[str]] = {
    "Bank": {"Checking", "Savings", "MoneyMarket", "TrustAccounts", "RentsHeldInTrust", "CashOnHand"},
    "Accounts Receivable": {"AccountsReceivable"},
    "Other Current Asset": {
        "AllowanceForBadDebts", "DevelopmentCosts", "EmployeeCashAdvances",
        "Inventory", "OtherCurrentAssets", "Investments", "PrepaidExpenses",
        "Retainage", "UndepositedFunds", "AssetsAvailableForSale",
    },
    "Fixed Asset": {
        "AccumulatedAmortization", "AccumulatedDepletion", "AccumulatedDepreciation",
        "Buildings", "DepletableAssets", "FurnitureAndFixtures",
        "IntangibleAssets", "LandAsset", "LeaseholdImprovements",
        "OtherFixedAssets", "MachineryAndEquipment", "Vehicles",
    },
    "Other Asset": {
        "LeaseBuyout", "OtherLongTermAssets", "SecurityDeposits",
        "Goodwill", "Licenses", "OrganizationalCosts",
    },
    "Accounts Payable": {"AccountsPayable"},
    "Credit Card": {"CreditCard"},
    "Other Current Liability": {
        "DirectDepositPayable", "LineOfCredit", "LoanPayable",
        "OtherCurrentLiabilities", "PayrollClearing", "PayrollTaxPayable",
        "FederalIncomeTaxPayable", "InsurancePayable",
        "SalesTaxPayable", "StateLocalIncomeTaxPayable",
    },
    "Long Term Liability": {
        "NotesPayable", "OtherLongTermLiabilities", "ShareholderNotesPayable",
    },
    "Equity": {
        "OpeningBalanceEquity", "PartnersEquity", "RetainedEarnings",
        "OwnersEquity", "PaidInCapitalOrSurplus", "PartnerContributions",
        "PartnerDistributions", "PreferredStock", "CommonStock", "TreasuryStock",
        "Healthcare", "PersonalIncome", "PersonalExpense",
    },
    "Income": {
        "NonProfitIncome", "OtherPrimaryIncome", "SalesOfProductIncome",
        "ServiceFeeIncome", "DiscountsRefundsGiven", "UnappliedCashPaymentIncome",
        "CashReceiptIncome",
    },
    "Cost of Goods Sold": {
        "EquipmentRentalCos", "OtherCostsOfServiceCos", "ShippingFreightDeliveryCos",
        "SuppliesMaterialsCogs", "CostOfLabor",
    },
    "Expense": {
        "AdvertisingPromotional", "BadDebts", "BankCharges", "Bookkeeper",
        "CharitableContributions", "CommissionsAndFees", "DuesSubscriptions",
        "EntertainmentMeals", "Equipment", "EquipmentRental",
        "FinanceCosts", "GlobalTaxExpense", "Insurance", "InterestPaid",
        "LegalProfessionalFees", "Meals", "OfficeExpenses",
        "OfficeGeneralAdministrativeExpenses", "OtherBusinessExpenses",
        "PayrollExpenses", "RentOrLeaseOfBuildings", "RepairMaintenance",
        "ShippingFreightDelivery", "SuppliesMaterials", "Taxes", "Travel",
        "TravelMeals", "Utilities", "Auto", "CostOfLabor",
        "DepreciationAmortizationExpense",
    },
    "Other Income": {
        "DividendIncome", "InterestEarned", "OtherInvestmentIncome",
        "OtherMiscellaneousIncome", "TaxExemptInterest",
    },
    "Other Expense": {
        "Depreciation", "ExchangeGainOrLoss", "OtherMiscellaneousExpense",
        "PenaltiesSettlements", "Amortization",
    },
}

ALL_TYPES = list(VALID_SUBTYPES.keys())


def is_valid_type(account_type: str) -> bool:
    return account_type in VALID_SUBTYPES


def is_valid_pair(account_type: str, account_subtype: str) -> bool:
    """True if the (type, subtype) pair is recognized."""
    if not account_subtype:
        return True  # Sub-type is optional
    valid = VALID_SUBTYPES.get(account_type)
    return valid is not None and account_subtype in valid


def validate_changes(diff: dict) -> dict:
    """Run sanity checks on a proposed sync diff.

    Returns {errors: [...], warnings: [...]}.
    Errors prevent apply; warnings just inform.
    """
    errors: list[dict] = []
    warnings: list[dict] = []

    seen_numbers: dict[str, str] = {}

    for change in diff.get("updates", []):
        fields = change.get("fields", {})
        new_type = fields.get("AccountType", {}).get("to")
        new_sub = fields.get("AccountSubType", {}).get("to")
        new_num = fields.get("AcctNum", {}).get("to")

        if new_type and not is_valid_type(new_type):
            errors.append({
                "account": change["client_name"],
                "message": f"Unrecognized AccountType: {new_type}",
            })
        if new_type and new_sub and not is_valid_pair(new_type, new_sub):
            warnings.append({
                "account": change["client_name"],
                "message": f"AccountSubType '{new_sub}' may not be valid for AccountType '{new_type}'",
            })
        if new_num:
            if new_num in seen_numbers and seen_numbers[new_num] != change["client_name"]:
                errors.append({
                    "account": change["client_name"],
                    "message": f"Account number {new_num} duplicated with '{seen_numbers[new_num]}'",
                })
            seen_numbers[new_num] = change["client_name"]

    for create in diff.get("creates", []):
        t = create.get("type")
        s = create.get("subtype")
        n = create.get("number")
        if t and not is_valid_type(t):
            errors.append({"account": create["name"], "message": f"Unrecognized AccountType: {t}"})
        if t and s and not is_valid_pair(t, s):
            warnings.append({
                "account": create["name"],
                "message": f"AccountSubType '{s}' may not be valid for AccountType '{t}'",
            })
        if n:
            if n in seen_numbers and seen_numbers[n] != create["name"]:
                errors.append({
                    "account": create["name"],
                    "message": f"Account number {n} duplicated with '{seen_numbers[n]}'",
                })
            seen_numbers[n] = create["name"]

    return {"errors": errors, "warnings": warnings}
