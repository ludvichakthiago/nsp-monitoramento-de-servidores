"""Active Directory login and nested Administrators group authorization."""
from __future__ import annotations

import os
import re
import ssl
import time


class AccessDenied(Exception):
    pass


class DirectoryUnavailable(Exception):
    pass



class Directory:
    def _connection(self, login, password):
        import ldap3
        from ldap3.core.exceptions import LDAPException

        host = os.environ.get('MONITOR_AD_HOST', '').strip()
        domain = os.environ.get('MONITOR_AD_DOMAIN', '').strip()
        base = os.environ.get('MONITOR_AD_BASE_DN', '').strip()
        if not all((host, domain, base, login, password)) or '://' in host or '/' in host:
            raise DirectoryUnavailable()
        scheme = os.environ.get('MONITOR_AD_SCHEME', 'ldaps').lower()
        if scheme not in ('ldap', 'ldaps'):
            raise DirectoryUnavailable()
        use_ssl = scheme == 'ldaps'
        tls = None
        if use_ssl:
            tls = ldap3.Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=os.environ.get('MONITOR_AD_CA_FILE') or None,
                            valid_names=[host], version=ssl.PROTOCOL_TLS_CLIENT)
        server = ldap3.Server(host, port=636 if use_ssl else 389, use_ssl=use_ssl,
                              tls=tls, connect_timeout=5, get_info=ldap3.NONE)
        connection = ldap3.Connection(server, user=login, password=password, auto_referrals=False,
                                      receive_timeout=8, raise_exceptions=False, read_only=True)
        try:
            if not connection.bind():
                if connection.result.get('result') == 49:
                    raise AccessDenied()
                raise DirectoryUnavailable()
            return connection
        except LDAPException:
            connection.unbind()
            raise DirectoryUnavailable() from None
        except (AccessDenied, DirectoryUnavailable):
            connection.unbind()
            raise

    def _identity(self, connection, query):
        import ldap3
        base = os.environ['MONITOR_AD_BASE_DN']
        attributes = ['objectGUID', 'sAMAccountName', 'displayName', 'userAccountControl', 'accountExpires', 'primaryGroupID', 'objectSid']
        connection.search(base, f'(&(objectCategory=person)(objectClass=user){query})', attributes=attributes, size_limit=2)
        if connection.result.get('result') != 0:
            raise DirectoryUnavailable()
        if len(connection.entries) != 1:
            raise AccessDenied()
        entry = connection.entries[0]
        values = entry.entry_attributes_as_dict
        def first(name, default=None):
            return next(iter(values.get(name, [])), default)
        if int(first('userAccountControl', 2)) & 2:
            raise AccessDenied()
        # Use raw FILETIME so an account set to "never expires" (0) is not
        # confused with a formatted datetime in 1601 by ldap3.
        expiry_values = entry.entry_raw_attributes.get('accountExpires', [])
        expiry = int(expiry_values[0]) if expiry_values else 0
        if expiry not in (0, 9223372036854775807):
            if expiry / 10_000_000 - 11641002600 <= time.time():
                raise AccessDenied()
        raw_guid = entry.entry_raw_attributes.get('objectGUID', [])
        if len(raw_guid) != 1 or len(raw_guid[0]) != 16:
            raise DirectoryUnavailable()
        identity = {'guid': raw_guid[0].hex(), 'login': str(first('sAMAccountName', '')),
                    'name': str(first('displayName', first('sAMAccountName', '')))}
        from ldap3.utils.conv import escape_filter_chars
        group_dn = os.environ.get('MONITOR_AD_GROUP_DN', '').strip()
        if not group_dn:
            raise DirectoryUnavailable()
        group_filter = f'(memberOf:1.2.840.113556.1.4.1941:={escape_filter_chars(group_dn)})'
        connection.search(entry.entry_dn, group_filter, search_scope=ldap3.BASE, attributes=['objectGUID'])
        if connection.result.get('result') != 0:
            raise DirectoryUnavailable()
        if not connection.entries:
            # Primary group membership is not represented by memberOf. Resolve
            # that group's SID before checking its nested membership as well.
            primary = first('primaryGroupID')
            raw_sid = entry.entry_raw_attributes.get('objectSid', [])
            if not primary or len(raw_sid) != 1 or len(raw_sid[0]) < 12:
                raise AccessDenied()
            import struct
            primary_sid = raw_sid[0][:-4] + struct.pack('<I', int(primary))
            sid_filter = ''.join('\\' + format(byte, '02x') for byte in primary_sid)
            connection.search(base, f'(&(objectClass=group)(objectSid={sid_filter}))',
                              attributes=['distinguishedName'], size_limit=2)
            if connection.result.get('result') != 0:
                raise DirectoryUnavailable()
            if len(connection.entries) != 1:
                raise AccessDenied()
            primary_dn = connection.entries[0].entry_dn
            if primary_dn.casefold() != group_dn.casefold():
                connection.search(primary_dn, group_filter, search_scope=ldap3.BASE, attributes=['objectGUID'])
                if connection.result.get('result') != 0:
                    raise DirectoryUnavailable()
                if not connection.entries:
                    raise AccessDenied()
        return identity

    def authenticate(self, login, password):
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', login or '') or not password or len(password) > 1024:
            raise AccessDenied()
        return self._lookup(f"{login}@{os.environ.get('MONITOR_AD_DOMAIN', '')}", password,
                            f'(sAMAccountName={login})')

    def refresh(self, guid):
        try:
            value = bytes.fromhex(guid)
            if len(value) != 16:
                raise ValueError()
        except (ValueError, TypeError):
            raise AccessDenied() from None
        encoded = ''.join('\\' + format(byte, '02x') for byte in value)
        return self._lookup(os.environ.get('MONITOR_AD_BIND_USER', ''), os.environ.get('MONITOR_AD_BIND_PASSWORD', ''),
                            f'(objectGUID={encoded})')

    def _lookup(self, user, password, query):
        from ldap3.core.exceptions import LDAPException
        connection = None
        try:
            connection = self._connection(user, password)
            return self._identity(connection, query)
        except (LDAPException, OSError, ValueError, KeyError, TypeError, OverflowError):
            raise DirectoryUnavailable() from None
        finally:
            if connection is not None:
                try:
                    connection.unbind()
                except LDAPException:
                    pass
