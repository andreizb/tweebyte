package ro.tweebyte.persistence.hibernate;

import java.sql.Types;
import org.hibernate.dialect.PostgreSQLDialect;
import org.hibernate.reactive.type.descriptor.jdbc.ReactiveArrayJdbcType;
import org.hibernate.type.descriptor.java.ArrayJavaType;
import org.hibernate.type.descriptor.java.JavaType;
import org.hibernate.type.descriptor.java.UUIDJavaType;
import org.hibernate.type.descriptor.jdbc.JdbcType;
import org.hibernate.type.descriptor.jdbc.UUIDJdbcType;
import org.hibernate.type.descriptor.jdbc.spi.JdbcTypeRegistry;
import org.hibernate.type.spi.TypeConfiguration;

/** Preserves PostgreSQL UUID arrays in Hibernate Reactive's native result discovery. */
public final class TweebytePostgreSQLDialect extends PostgreSQLDialect {
	private static final JdbcType UUID_ARRAY = new ReactiveArrayJdbcType(UUIDJdbcType.INSTANCE) {
		@Override
		public JavaType<?> getRecommendedJavaType(Integer precision, Integer scale,
			TypeConfiguration configuration) {
			return new ArrayJavaType<>(UUIDJavaType.INSTANCE);
		}
	};

	@Override
	public JdbcType resolveSqlTypeDescriptor(String typeName, int jdbcTypeCode, int precision, int scale,
		JdbcTypeRegistry registry) {
		if (jdbcTypeCode == Types.ARRAY && ("UUID_ARRAY".equalsIgnoreCase(typeName) || "_uuid".equals(typeName))) {
			return UUID_ARRAY;
		}
		return super.resolveSqlTypeDescriptor(typeName, jdbcTypeCode, precision, scale, registry);
	}
}
