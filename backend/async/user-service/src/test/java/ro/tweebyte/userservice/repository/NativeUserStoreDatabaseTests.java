/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.userservice.repository;

import org.hibernate.cfg.Configuration;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;

import ro.tweebyte.userservice.entity.MediaAssetEntity;
import ro.tweebyte.userservice.entity.UserEntity;

@EnabledIfEnvironmentVariable(named = "TWEEBYTE_USER_JDBC_URL", matches = ".+")
class NativeUserStoreDatabaseTests {

	@Test
	void applicationUserOperationsCommitAndRollBackOnBothCallers() throws Exception {
		Configuration config = new Configuration().addAnnotatedClass(UserEntity.class).addAnnotatedClass(MediaAssetEntity.class)
			.setProperty("hibernate.connection.url", System.getenv("TWEEBYTE_USER_JDBC_URL"))
			.setProperty("hibernate.connection.username", System.getenv("TWEEBYTE_USER_DB_USER"))
			.setProperty("hibernate.connection.password", System.getenv("TWEEBYTE_USER_DB_PASSWORD"))
			.setProperty("hibernate.hbm2ddl.auto", "validate");
		String uuidType = System.getenv("TWEEBYTE_USER_UUID_TYPE");
		if (uuidType != null) {
			config.setProperty("hibernate.type.preferred_uuid_jdbc_type", uuidType);
		}
		if (System.getenv("TWEEBYTE_USER_JDBC_URL").startsWith("jdbc:oracle:")) {
			config.addResource("META-INF/media-oracle.xml");
		}
		UserStoreContract.verify(config);
	}

}
