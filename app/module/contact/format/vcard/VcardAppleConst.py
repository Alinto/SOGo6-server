# vCard parameters and properties of Apple Contacts, of macOS and iOS, read and written by its own serializers only
# (CardContactSerializerVcard3Apple, CardContactDeserializerVcard3Apple).

# Apple Contacts writes a date without year (BDAY, X-ABDATE) in the year of its X-APPLE-OMIT-YEAR parameter, 1604 (a
# leap year), and the name of the messaging service of an IMPP in its X-SERVICE-TYPE parameter (Skype, Jabber...).
PARAM_X_APPLE_OMIT_YEAR: str = "X-APPLE-OMIT-YEAR"
APPLE_OMITTED_YEAR: str = "1604"
PARAM_X_SERVICE_TYPE: str = "X-SERVICE-TYPE"
# Apple Contacts shows a card as a company with X-ABShowAs:COMPANY, vCard 3.0 having no KIND (KIND:org in 4.0).
PROP_X_ABSHOWAS: str = "X-ABShowAs"
ABSHOWAS_COMPANY: str = "COMPANY"
